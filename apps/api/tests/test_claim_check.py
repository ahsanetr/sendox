"""The brief as a source of truth about the merchant's own offer.

The rest of the claim checker is covered in `test_claims.py`; this file is
about the one source that was missing, and the reason it was missing cost nine
of eleven evaluation emails their verdict.
"""

from __future__ import annotations

from sendox_api.services import claim_check

# ------------------------------------------- the brief is a source of its own


def test_a_discount_the_merchant_stated_is_backed_by_their_own_brief() -> None:
    """A merchant is the authority on their own offer.

    Twenty-seven of the December evaluation's thirty-nine blockers were "the
    email states a discount that nothing here can back up", and the discount
    was in the brief: a Shopify sale run through a discount code leaves
    `compare_at_price` untouched on every product, so there is nothing in the
    catalogue to find.
    """
    evidence = claim_check.Evidence()
    evidence.add("what you asked for", "30% off everything this weekend")
    claim = claim_check.Claim(text="30% off everything this weekend", kind="discount")

    assert claim_check.verify([claim], evidence) == []


def test_a_figure_the_brief_never_mentioned_is_still_refused() -> None:
    """The brief being a source does not let the model pick a number."""
    evidence = claim_check.Evidence()
    evidence.add("what you asked for", "run a sale on the bath mats")
    claim = claim_check.Claim(text="40% off all bath mats", kind="discount")

    findings = claim_check.verify([claim], evidence)

    assert findings, "an invented figure must not pass because the brief mentioned a sale"
