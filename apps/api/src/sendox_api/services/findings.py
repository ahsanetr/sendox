"""What a validation check reports, and how severe it is (scope M12).

Every check in this module's siblings returns `Finding`s and nothing else. The
shape is small on purpose: a check that could also set a status, or write a
row, or decide an email's fate, is a check that cannot be run twice or tested
alone.

**Severity is about consequence, not confidence.** A `BLOCKER` is not "we are
very sure this is wrong" — it is "if this is wrong, the email must not go".
A fabricated discount is a blocker at any confidence, because the cost of being
wrong is a merchant honouring a price they never set. A clumsy sentence is a
note even when we are certain, because nothing bad happens if it ships.

Getting that backwards is the usual way these systems fail: severities get
assigned by how loudly the detector fired, everything becomes a warning, and
people stop reading warnings. There are three levels and the middle one is
meant to be rare.

`quote` carries the exact text at fault. A finding that says "a price claim
could not be verified" without saying which one makes a person re-read the
whole email to find it, and they will not — they will approve it.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import Any


class Severity(enum.StrEnum):
    BLOCKER = "blocker"
    # "Please confirm": the email says something nobody gave us — not the
    # merchant, not the catalogue, not the site. It is not known to be wrong,
    # and the merchant is the one person who knows, so it is put to them as a
    # question with two answers: it is true (and becomes their statement), or
    # take it out. It used to be a blocker, which treated "we cannot tell" as
    # "this is false" and stopped nine emails of eleven.
    CONFIRM = "confirm"
    WARNING = "warning"
    NOTE = "note"


# For sorting: a person reads the top of a list.
ORDER = {Severity.BLOCKER: 0, Severity.CONFIRM: 1, Severity.WARNING: 2, Severity.NOTE: 3}


@dataclass(frozen=True, slots=True)
class Finding:
    """One thing wrong with one email, in terms a merchant can act on."""

    # Which check found it: claim, spam, compliance, voice, structure.
    check: str
    severity: Severity
    # One sentence, written for the merchant. Not a rule id.
    summary: str
    # The evidence: what we compared it against, and what we found.
    detail: str = ""
    # The exact words at fault, so nobody has to hunt for them.
    quote: str = ""
    # Where in the message: "subject", "body.proof", "cta.label".
    where: str = ""
    # For a claim: what kind of claim it was — discount, deadline, price.
    kind: str = ""

    def as_log(self) -> dict[str, Any]:
        return {
            "check": self.check,
            "severity": self.severity.value,
            "summary": self.summary,
            "detail": self.detail,
            "quote": self.quote,
            "where": self.where,
            "kind": self.kind,
        }


def worst(findings: list[Finding]) -> Severity | None:
    if not findings:
        return None
    return min((finding.severity for finding in findings), key=lambda s: ORDER[s])


def sorted_findings(findings: list[Finding]) -> list[Finding]:
    """Blockers first, then warnings, then notes; stable within a level."""
    return sorted(findings, key=lambda finding: ORDER[finding.severity])


def blocked(findings: list[Finding]) -> bool:
    return any(finding.severity is Severity.BLOCKER for finding in findings)


def to_confirm(findings: list[Finding]) -> list[Finding]:
    """The claims waiting on the merchant's word."""
    return [finding for finding in findings if finding.severity is Severity.CONFIRM]
