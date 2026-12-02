"""Move the images we made onto S3, and rewrite the URLs that point at them.

Run once, during the cutover, after `ASSETS_*` is set and before DNS moves.

    uv run python scripts/migrate_assets_to_s3.py          # dry run, prints a plan
    uv run python scripts/migrate_assets_to_s3.py --apply

Three columns hold these URLs: `brand_assets.darkened_url`,
`brand_profiles.logo_on_dark_url` and `email_templates.image_url`. What goes
and what stays is not uniform, and getting it wrong is how a brand's email
ends up with a broken picture in it:

**Derived images move.** A darkened hero and a recoloured logo were written to
local disk by us, and local disk on Railway is ephemeral. They go to
`assets/<tenant_id>/<name>`.

**Operator-uploaded library images move.** They were written to `var/library`
and served by the API, so they have the same problem. They go to
`library/<slug>.<ext>`.

**Seeded library images stay exactly as they are.** Their nine `image_url`
values are hardcoded as `/library/<slug>.webp` in `services/templates.py`, and
the files ship inside the web app's `public/` directory — so Vercel's CDN
already serves them, from an edge near the reader rather than from Sydney.
Rewriting them would be slower *and* contradicted by the source on the next
`templates.sync`.

**External URLs stay.** One `logo_on_dark_url` points at a merchant's own
Shopify CDN. It was never ours and must not be touched.

Idempotent: a URL already on the assets origin is skipped, so a re-run after a
partial failure costs nothing.
"""

from __future__ import annotations

import argparse
import re
import sys
import uuid
from pathlib import Path

from sqlalchemy import text

from sendox_api.config import Settings, get_settings
from sendox_api.db import global_session, tenant_session
from sendox_api.services import asset_store

# `/assets/<name>`, with or without an origin in front of it. The name pattern
# is the same one the serving route accepts, so nothing outside what we wrote
# can match — a URL shaped like someone else's path is left alone.
DERIVED = re.compile(
    r"^(?:https?://[^/]+)?/assets/(?P<name>(?:logo-)?[A-Za-z0-9]+-[a-z]+\.(?:jpg|png))$"
)

# Operator uploads only: an absolute URL on our own API. The relative form is
# the seeded set, which Vercel serves and which must not move.
UPLOADED_LIBRARY = re.compile(
    r"^https?://[^/]+/library/(?P<name>[a-z0-9][a-z0-9-]*\.(?:png|jpg|jpeg|webp|gif))(?P<query>\?.*)?$"
)


class Mover:
    def __init__(self, settings: Settings, *, apply: bool) -> None:
        self.settings = settings
        self.apply = apply
        self.moved = 0
        self.skipped = 0
        self.missing: list[str] = []
        self.left_alone = 0

    def _already_there(self, url: str) -> bool:
        base = (self.settings.assets_public_base_url or "").rstrip("/")
        return bool(base) and url.startswith(base)

    def _upload(self, source: Path, key: str, content_type: str) -> str | None:
        """Returns the new URL, or None when the local file is not there."""
        if not source.is_file():
            self.missing.append(str(source))
            return None
        if self.apply:
            cache = (
                asset_store.LIBRARY_CACHE
                if key.startswith("library/")
                else asset_store.IMMUTABLE_CACHE
            )
            return asset_store.put(
                self.settings,
                key,
                source.read_bytes(),
                content_type=content_type,
                cache_control=cache,
            )
        return asset_store.public_url(self.settings, key)

    def derived(self, tenant_id: uuid.UUID, url: str) -> str | None:
        if self._already_there(url):
            self.skipped += 1
            return None
        match = DERIVED.match(url)
        if match is None:
            # An external CDN, or something we did not write. Not ours to move.
            self.left_alone += 1
            return None
        name = match.group("name")
        kind = "image/png" if name.endswith(".png") else "image/jpeg"
        new = self._upload(
            Path(self.settings.assets_dir) / name, asset_store.asset_key(tenant_id, name), kind
        )
        if new:
            self.moved += 1
        return new

    def library(self, url: str) -> str | None:
        if self._already_there(url):
            self.skipped += 1
            return None
        match = UPLOADED_LIBRARY.match(url)
        if match is None:
            # The seeded, relative form. Vercel serves it; leave it.
            self.left_alone += 1
            return None
        name = match.group("name")
        suffix = Path(name).suffix
        kind = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".gif": "image/gif",
        }.get(suffix, "application/octet-stream")
        new = self._upload(
            Path(self.settings.library_dir) / name, asset_store.library_key(name), kind
        )
        if new is None:
            return None
        self.moved += 1
        # The version marker is what busts a cache when an operator replaces a
        # picture under the same slug, so it survives the move.
        return f"{new}{match.group('query') or ''}"


def run(settings: Settings, *, apply: bool) -> int:
    if not asset_store.configured(settings):
        print("ASSETS_* is not configured — nothing to migrate to.", file=sys.stderr)
        return 2

    mover = Mover(settings, apply=apply)
    verb = "MOVING" if apply else "would move"

    with global_session(settings) as session:
        tenants = [r[0] for r in session.execute(text("SELECT id FROM tenants ORDER BY name"))]

    for tenant_id in tenants:
        with tenant_session(settings, tenant_id) as session:
            for table, column in (
                ("brand_assets", "darkened_url"),
                ("brand_profiles", "logo_on_dark_url"),
            ):
                rows = session.execute(
                    text(f"SELECT id, {column} FROM {table} WHERE {column} IS NOT NULL")
                ).all()
                for row in rows:
                    new = mover.derived(tenant_id, row[1])
                    if new is None:
                        continue
                    print(f"  {verb}  {table}.{column}  {row[1][:60]} -> {new[:70]}")
                    if apply:
                        session.execute(
                            text(f"UPDATE {table} SET {column} = :url WHERE id = :id"),
                            {"url": new, "id": row[0]},
                        )

    # The library is not workspace-owned, so it is read without a tenant.
    with global_session(settings) as session:
        rows = session.execute(
            text("SELECT slug, image_url FROM email_templates WHERE image_url IS NOT NULL")
        ).all()

    # `email_templates` is writable only by the owner role, which is the same
    # reason the admin router uses a plain sessionmaker for it.
    from sendox_api.db import get_sessionmaker

    with get_sessionmaker(settings)() as owner:
        for slug, url in rows:
            new = mover.library(url)
            if new is None:
                continue
            print(f"  {verb}  email_templates.image_url  {slug}  -> {new[:70]}")
            if apply:
                owner.execute(
                    text("UPDATE email_templates SET image_url = :url WHERE slug = :slug"),
                    {"url": new, "slug": slug},
                )
        if apply:
            owner.commit()

    print()
    print(f"moved      : {mover.moved}")
    print(f"already S3 : {mover.skipped}")
    print(f"left alone : {mover.left_alone}  (seeded library URLs and merchant CDNs)")
    if mover.missing:
        print(f"MISSING locally, URL left pointing at the old place: {len(mover.missing)}")
        for path in mover.missing:
            print(f"   {path}")
        # Not a failure: the row still points where it did, which is no worse
        # than before. But it is the one outcome somebody must look at.
    if not apply:
        print("\nDry run. Re-run with --apply to perform it.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="perform the migration")
    args = parser.parse_args()
    return run(get_settings(), apply=args.apply)


if __name__ == "__main__":
    raise SystemExit(main())
