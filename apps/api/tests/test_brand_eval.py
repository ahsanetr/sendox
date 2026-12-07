"""The brand-detection evaluation, run offline on every push.

Brand detection is a pile of judgements about how themes are built, and each
was written while looking at one shop. A fix for one theme that breaks another
is the failure mode, and this is what catches it: detection run over saved
copies of seven real storefronts and compared with answers a person wrote down
by looking at the live shops.

It could not run before. `scripts/brand_eval.py` kept its snapshots in
`var/brand-eval/`, outside git, so the check skipped everywhere except the
laptop that made them — which means a change breaking four shops would have
been invisible to CI and to everybody else. The snapshots are committed now,
gzipped, exactly as fetched.

No network. `snapshot --all` is the only thing that visits anybody, at one
request per second, by hand.
"""

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

from sendox_api.services import brand_identity

HERE = Path(__file__).parent
FIXTURES = HERE / "fixtures" / "brand-eval"
ANSWERS = HERE / "fixtures" / "brand_expectations.json"


def _script() -> Any:
    """`scripts/brand_eval.py`, which is a script and not a package."""
    spec = importlib.util.spec_from_file_location(
        "brand_eval", HERE.parent / "scripts" / "brand_eval.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _answers() -> dict[str, dict[str, object]]:
    data = json.loads(ANSWERS.read_text(encoding="utf-8"))
    return {shop: fields for shop, fields in data.items() if not shop.startswith("_")}


def _blocked() -> dict[str, str]:
    """Shops that answer the bot with something that is not their shop."""
    data = json.loads(ANSWERS.read_text(encoding="utf-8"))
    return dict(data.get("_blocked") or {})


def _snapshot(shop: str) -> Path | None:
    folder = FIXTURES / shop
    return folder if (folder / "home.html.gz").exists() else None


# ------------------------------------------------------- the evaluation runs


@pytest.mark.parametrize("shop", sorted(_answers()))
def test_every_saved_shop_still_reads_the_way_a_person_said_it_should(shop: str) -> None:
    """A fix for one theme that breaks another fails here."""
    folder = _snapshot(shop)
    if folder is None:
        # Not a skip-and-forget: a shop with no snapshot has to be recorded as
        # blocked, with a reason, and that is asserted below.
        pytest.skip(f"{shop} is recorded as blocked: {_blocked().get(shop)}")

    found = _script().detect(folder)
    wrong = {
        field: (found.get(field), expected)
        for field, expected in _answers()[shop].items()
        if found.get(field) != expected
    }

    assert not wrong, f"{shop}: (found, expected) {wrong}"


def test_the_evaluation_is_actually_evaluating_something() -> None:
    """The check this file exists to prevent: an evaluation that passes
    because there is nothing in it. It skipped everywhere for a day."""
    snapshots = [shop for shop in _answers() if _snapshot(shop)]
    checked = sum(len(_answers()[shop]) for shop in snapshots)

    assert len(snapshots) >= 6, f"only {len(snapshots)} shops have a saved page"
    assert checked >= 25, f"only {checked} expectations are being checked"


def test_a_shop_with_no_snapshot_has_a_recorded_reason() -> None:
    """So that deleting a fixture cannot quietly shrink the evaluation."""
    for shop in _answers():
        if _snapshot(shop) is None:
            assert shop in _blocked(), f"{shop} has no snapshot and no recorded reason"
            assert _blocked()[shop].strip(), f"{shop}'s reason is empty"


def test_every_answer_names_a_field_detection_produces() -> None:
    """An expectation for a field that does not exist is never checked and
    never fails, which is the quietest way for this file to rot."""
    shop = next(s for s in sorted(_answers()) if _snapshot(s))
    produced = set(_script().detect(_snapshot(shop)))

    for name, fields in _answers().items():
        unknown = set(fields) - produced
        assert not unknown, f"{name} expects fields detection does not produce: {unknown}"


# --------------------------------------------- a page that is not a shop at all


def test_a_page_that_is_not_a_storefront_is_refused_rather_than_read() -> None:
    """gymshark.com answers SendoxBot with a 70 KB page that has no title.
    Detection read it anyway and returned name="" with a #000000 palette for
    a brand whose buttons are #0d1012 — four expectations that looked like a
    detection bug and were a page that was never the shop.
    """
    gate = '<html lang=""><head><script>var x = 1;</script></head><body><div></div></body></html>'

    assert brand_identity.not_a_storefront(gate)


@pytest.mark.parametrize("shop", sorted(s for s in _answers() if _snapshot(s)))
def test_a_real_storefront_is_never_refused(shop: str) -> None:
    """The first version of that guard keyed on `shopify.exit_interstitial`,
    which is in every Shopify page's script bundle: it would have refused all
    seven shops. Hence a test over the real pages rather than a crafted one.
    """
    folder = _snapshot(shop)
    assert folder is not None
    html = _script()._read(folder, "home.html")

    assert brand_identity.not_a_storefront(html) is None


def test_the_markers_are_what_a_gate_page_says() -> None:
    for marker in ("Enter store using password", "cf-browser-verification"):
        assert brand_identity.not_a_storefront(f"<title>x</title>{marker}")
