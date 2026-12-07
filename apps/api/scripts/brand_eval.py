"""Check what Sendox reads off a storefront against what is actually true.

Brand detection is a pile of judgements about how themes are built, and every
one of them was written while looking at a single shop. Fixing it for one shop
has broken it for another more than once, and nothing said so until somebody
happened to test the other shop again.

This is what says so. It keeps a saved copy of each test shop's home page and
stylesheets, runs detection over all of them offline, and compares the result
with answers a person wrote down.

    uv run python scripts/brand_eval.py run             # offline, no requests
    uv run python scripts/brand_eval.py snapshot --all  # refresh all seven
    uv run python scripts/brand_eval.py snapshot https://shop.example

`run` makes no requests at all, so it can run after every change and in CI.
`snapshot` is the only thing that visits anybody: one request per second,
sequentially, with the bot's own user agent.

**The snapshots are in the repository**, gzipped, under
`tests/fixtures/brand-eval/`. They were kept out of git when this was written,
and the consequence was that the evaluation could not be run at all: the
snapshots lived on one laptop, so a change that broke detection for four of
the seven shops would have been invisible to everyone else and to CI. A few
hundred kilobytes of other people's public HTML is the price of the check
being real. They are saved exactly as fetched — not trimmed to what detection
reads today — because the point is to notice when detection starts reading
something else.

The answers live in `tests/fixtures/brand_expectations.json`, which is small
and is ours. Which shops are in the evaluation is read from that file: adding
a shop is adding its answers, and there is no second list to keep in step.
"""

import asyncio
import gzip
import json
import sys
from pathlib import Path
from urllib.parse import urlparse

import httpx

from sendox_api.clients import site_regions
from sendox_api.services import brand_identity, site_colors, site_fonts

ROOT = Path(__file__).resolve().parent.parent
# Saved pages, in the repository, so the evaluation runs anywhere.
FIXTURES = ROOT / "tests" / "fixtures" / "brand-eval"
EXPECTATIONS = ROOT / "tests" / "fixtures" / "brand_expectations.json"

# One request a second, and no two shops at once. These are seven companies
# who did not ask to be crawled.
PACE = 1.0


def expectations() -> dict[str, dict[str, object]]:
    if not EXPECTATIONS.exists():
        return {}
    loaded = json.loads(EXPECTATIONS.read_text(encoding="utf-8"))
    return {host: answers for host, answers in loaded.items() if not host.startswith("_")}


def shops() -> list[str]:
    """The shops in the evaluation, read off the answers rather than listed."""
    return sorted(expectations())


def host_of(origin: str) -> str:
    return urlparse(origin).netloc.lower().removeprefix("www.")


def _dir(origin: str) -> Path:
    return FIXTURES / host_of(origin)


def _read(folder: Path, name: str) -> str:
    """A saved file, gzipped in the repository or plain on a working copy."""
    packed = folder / f"{name}.gz"
    if packed.exists():
        return gzip.decompress(packed.read_bytes()).decode("utf-8", "replace")
    return (folder / name).read_text(encoding="utf-8")


def _write(folder: Path, name: str, text: str) -> int:
    """Saved gzipped: these are whole home pages, and most of that is markup."""
    data = gzip.compress(text.encode("utf-8"), mtime=0)
    (folder / f"{name}.gz").write_bytes(data)
    (folder / name).unlink(missing_ok=True)
    return len(data)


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
        # Where the request actually ended up. A shop that redirects to `www`
        # or to another domain resolves its logo paths against *that* host,
        # and recording the address we asked for made those paths wrong.
        landed = str(response.url).rstrip("/")
        settled = f"{urlparse(landed).scheme}://{urlparse(landed).netloc}"
        refusal = brand_identity.not_a_storefront(html)
        if refusal:
            # Saving it would mean writing answers against a page that is not
            # the shop, which is how four expectations came to look like a
            # detection bug.
            print(f"not saved {host_of(origin)}: {refusal}")
            return
        css = await brand_identity._stylesheets(client, html, settled, pace=PACE)
    html_bytes = _write(target, "home.html", html)
    css_bytes = _write(target, "theme.css", css)
    (target / "origin.txt").write_text(settled, encoding="utf-8")
    print(
        f"saved {target.name}: {html_bytes // 1024} KB of HTML, "
        f"{css_bytes // 1024} KB of CSS, gzipped"
    )


async def snapshot_all() -> None:
    """Refresh every shop in the evaluation, politely and one at a time."""
    for index, host in enumerate(shops()):
        if index:
            await asyncio.sleep(PACE)
        try:
            await snapshot(f"https://{host}")
        except (httpx.HTTPError, OSError) as exc:
            # One shop refusing is not a reason to lose the other six.
            print(f"skipped {host}: {type(exc).__name__}: {exc}")


def detect(folder: Path) -> dict[str, object]:
    """Everything detection concludes from a saved page, without a network."""
    origin = (folder / "origin.txt").read_text(encoding="utf-8").strip()
    html = _read(folder, "home.html")
    css = _read(folder, "theme.css")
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


def saved() -> list[Path]:
    """The shops there is a saved page for."""
    return sorted(
        folder
        for folder in FIXTURES.glob("*")
        if (folder / "home.html.gz").exists() or (folder / "home.html").exists()
    )


def run() -> int:
    expected_all = expectations()
    folders = saved()
    if not folders:
        print("no snapshots — run `snapshot --all` first")
        return 1

    failures = 0
    have = {folder.name for folder in folders}
    for host in shops():
        if host not in have:
            print(f"\n{host}\n  --   no snapshot: it may be gating the bot")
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
    checked = sum(len(answers) for host, answers in expected_all.items() if host in have)
    missing = [host for host in shops() if host not in have]
    print(f"\n{failures} of {checked} expectations failed across {len(folders)} shops")
    if missing:
        print(f"{len(missing)} shop(s) with no snapshot: {', '.join(missing)}")
    return 1 if failures else 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1:] == ["snapshot", "--all"]:
        asyncio.run(snapshot_all())
    elif len(sys.argv) >= 3 and sys.argv[1] == "snapshot":
        for url in sys.argv[2:]:
            asyncio.run(snapshot(url))
    elif len(sys.argv) == 2 and sys.argv[1] == "run":
        sys.exit(run())
    else:
        print(__doc__)
        sys.exit(2)
