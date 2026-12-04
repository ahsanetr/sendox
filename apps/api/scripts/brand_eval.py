"""Check what Sendox reads off a storefront against what is actually true.

Brand detection is a pile of judgements about how themes are built, and every
one of them was written while looking at a single shop. Fixing it for one shop
has broken it for another more than once, and nothing said so until somebody
happened to test the other shop again.

This is what says so. It keeps a saved copy of each test shop's home page and
stylesheets, runs detection over all of them offline, and compares the result
with answers a person wrote down.

    uv run python scripts/brand_eval.py snapshot https://shop.example
    uv run python scripts/brand_eval.py run

`snapshot` makes a handful of requests, once. `run` makes none, so it can be
run after every change without visiting anybody's shop.

Snapshots live in `var/brand-eval/`, outside git: they are other companies'
pages, and megabytes of them. The answers live in
`tests/fixtures/brand_expectations.json`, which is small and is ours.
"""

import asyncio
import json
import sys
from pathlib import Path
from urllib.parse import urlparse

import httpx

from sendox_api.clients import site_regions
from sendox_api.services import brand_identity, site_colors, site_fonts

ROOT = Path(__file__).resolve().parent.parent
SNAPSHOTS = ROOT / "var" / "brand-eval"
EXPECTATIONS = ROOT / "tests" / "fixtures" / "brand_expectations.json"


def _dir(origin: str) -> Path:
    return SNAPSHOTS / urlparse(origin).netloc.lower().removeprefix("www.")


async def snapshot(origin: str) -> None:
    origin = origin.rstrip("/")
    target = _dir(origin)
    target.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient(
        timeout=brand_identity.REQUEST_TIMEOUT,
        follow_redirects=True,
        headers={"User-Agent": brand_identity.USER_AGENT},
    ) as client:
        response = await client.get(origin)
        response.raise_for_status()
        html = response.text
        css = await brand_identity._stylesheets(client, html, origin)
    (target / "home.html").write_text(html, encoding="utf-8")
    (target / "theme.css").write_text(css, encoding="utf-8")
    (target / "origin.txt").write_text(origin, encoding="utf-8")
    print(f"saved {target.name}: {len(html) // 1024} KB of HTML, {len(css) // 1024} KB of CSS")


def detect(folder: Path) -> dict[str, object]:
    """Everything detection concludes from a saved page, without a network."""
    origin = (folder / "origin.txt").read_text(encoding="utf-8").strip()
    html = (folder / "home.html").read_text(encoding="utf-8")
    css = (folder / "theme.css").read_text(encoding="utf-8")
    # Cut exactly where production cuts. The snapshot is the whole page, and
    # for a while production read only its first 900 KB: this check passed on
    # four shops whose logo and social links the real crawl never saw.
    html = html.encode("utf-8")[: brand_identity.MAX_HTML_BYTES].decode("utf-8", "replace")

    facts = site_regions.read_home(html, origin)
    candidates = brand_identity.logo_candidates(
        html, origin, declared=facts.logo_url or None, brand=facts.name
    )
    fonts = site_fonts.read(css) or site_fonts.from_font_links(html)
    roles = site_colors.read(css)
    return {
        "name": facts.name,
        # The file's name, not its address: the version number in the query
        # changes whenever the merchant re-uploads the same logo.
        "logo": urlparse(candidates[0]).path.rsplit("/", 1)[-1] if candidates else None,
        "logo_is_code": brand_identity.has_inline_svg_logo(html, origin),
        "font_body": fonts["body"].family if "body" in fonts else None,
        "font_heading": fonts["heading"].family if "heading" in fonts else None,
        **{f"color_{role}": value for role, value in roles.as_dict().items()},
    }


def run() -> int:
    expected_all = (
        json.loads(EXPECTATIONS.read_text(encoding="utf-8")) if EXPECTATIONS.exists() else {}
    )
    folders = sorted(p for p in SNAPSHOTS.glob("*") if (p / "home.html").exists())
    if not folders:
        print("no snapshots — run `snapshot <url>` first")
        return 1

    failures = 0
    for folder in folders:
        found = detect(folder)
        expected = expected_all.get(folder.name, {})
        print(f"\n{folder.name}")
        for key, value in found.items():
            if key in expected:
                ok = expected[key] == value
                failures += 0 if ok else 1
                mark = "ok  " if ok else "FAIL"
                tail = "" if ok else f"   (expected {expected[key]!r})"
            else:
                mark, tail = "    ", ""
            print(f"  {mark} {key:<16} {value!r}{tail}")
    checked = sum(len(v) for k, v in expected_all.items() if not k.startswith("_"))
    print(f"\n{failures} of {checked} expectations failed across {len(folders)} shops")
    return 1 if failures else 0


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "snapshot":
        for url in sys.argv[2:]:
            asyncio.run(snapshot(url))
    elif len(sys.argv) == 2 and sys.argv[1] == "run":
        sys.exit(run())
    else:
        print(__doc__)
        sys.exit(2)
