"""The prompt template library (scope M8 FE-3).

Every prompt this product sends to a model is built from a template that lives
here, and nowhere else. Three reasons, all learned the expensive way by people
who did it the other way round:

**A prompt is a version, not a string.** When output quality changes, the first
question is "what changed in the prompt", and an f-string buried in a service
cannot answer it. Templates carry an `id` and a `version`; both are written into
every prompt log, so a run is always traceable to the exact text that produced
it. Change the text, raise the version — they are one edit, which is why the
version lives beside the body rather than in a changelog someone forgets.

**Slots are declared.** A template names the slots it needs. Rendering with a
slot missing raises rather than quietly emitting the literal `{brand_context}`
into the prompt, which a model will cheerfully try to interpret.

**The system prompt is part of the template.** Splitting the instructions
between a system message defined in one file and a user message built in
another is how the two drift apart.

Templates are deliberately plain text with `{slot}` markers rather than Jinja.
The logic belongs in the assembler, which can be tested; a template that can
branch is a program nobody will read as one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

SLOT_PATTERN = re.compile(r"\{([a-z_][a-z0-9_]*)\}")


class MissingSlots(ValueError):
    """A template was rendered without everything it declared it needs."""

    def __init__(self, template_id: str, missing: set[str]) -> None:
        self.template_id = template_id
        self.missing = missing
        super().__init__(f"{template_id} is missing slots: {', '.join(sorted(missing))}")


@dataclass(frozen=True, slots=True)
class PromptTemplate:
    """One versioned prompt, in two halves.

    `system` sets the role and the hard rules; `body` carries the assembled
    context and the task. Both are rendered with the same slots.
    """

    id: str
    version: int
    purpose: str
    system: str
    body: str

    @property
    def slots(self) -> set[str]:
        return set(SLOT_PATTERN.findall(self.system)) | set(SLOT_PATTERN.findall(self.body))

    def render(self, **values: str) -> tuple[str, str]:
        """Return (system, body). Raises if a declared slot was not supplied.

        An unsupplied slot is a bug in the caller, not a reason to send a prompt
        with `{brand_context}` still in it and hope the model ignores it.
        """
        missing = self.slots - set(values)
        if missing:
            raise MissingSlots(self.id, missing)
        # Only declared slots are substituted; any other brace in the text is
        # left alone, because personalisation tokens like {first_name} are
        # supposed to survive into the model's output.
        return _fill(self.system, values), _fill(self.body, values)


def _fill(text: str, values: dict[str, str]) -> str:
    return SLOT_PATTERN.sub(
        lambda match: values.get(match.group(1), match.group(0)),
        text,
    )


# --------------------------------------------------------------------- library

EMAIL_COPY_V2 = PromptTemplate(
    id="email.copy",
    version=2,
    purpose="Write one marketing email in the brand's voice (M10 FE-1..5)",
    system=(
        "You are the copywriter for an e-commerce brand. You write marketing "
        "emails that sound like someone at the brand wrote them, because the "
        "brand's own words are in front of you.\n"
        "\n"
        "Hard rules:\n"
        "- Use only facts present in the context you are given. Do not invent a "
        "discount, a deadline, a product, a price or a claim about quality. If "
        "you want to say something you cannot source, leave it out.\n"
        "- Obey the brand's stated rules exactly. A rule is not a suggestion.\n"
        "- Write in the brand's voice, not in generic marketing English. Avoid "
        "'Elevate your', 'Discover', 'Unlock', 'game-changer', 'curated', and "
        "exclamation marks unless the brand's own copy uses them.\n"
        "- Personalisation tokens must be written as {token|fallback}, with the "
        "fallback always filled in — for example {first_name|there}. Never "
        "invent a customer's name.\n"
        "- Never start a sentence with a token. The fallback is lowercase, so "
        "'{first_name|there}, it has turned cold' reads as a typo to everyone "
        "whose name you do not have — which is most of the list. Put the token "
        "after a greeting or inside the sentence: 'Morning {first_name|there}'.\n"
        "- Return JSON only."
    ),
    body=(
        "{brand_context}\n"
        "\n"
        "{retrieved_context}\n"
        "\n"
        "{product_context}\n"
        "\n"
        "{audience_context}\n"
        "\n"
        "# The email to write\n"
        "\n"
        "{brief}\n"
        "\n"
        "# Available personalisation tokens\n"
        "\n"
        "{tokens}\n"
        "\n"
        "# Output\n"
        "\n"
        "{schema}"
    ),
)


EMAIL_COPY_SCHEMA = """Return a single JSON object, no prose around it:

{
  "subject_variants": ["three to five subjects, each under 60 characters"],
  "preheader": "the line shown after the subject in an inbox, under 100 characters",
  "body": {
    "hook": "the opening. One or two sentences that earn the next line.",
    "value": "what this is and why it is worth the reader's attention.",
    "proof": "evidence from the context: a product detail, or a fact the brand
              states about itself. Empty string if the context gives you nothing
              honest to use.",
    "close": "the sentence before the button."
  },
  "cta": {"label": "under 25 characters", "url": "a URL from the context, or null"},
  "tokens_used": ["every personalisation token you wrote, e.g. first_name"],
  "sources": ["the product titles or page URLs whose facts you used"],
  "notes": "anything you could not say because the context did not support it"
}

Rules:
- `subject_variants` must be genuinely different approaches, not one sentence
  reworded three times.
- `proof` must be traceable to `sources`. An unsourced claim is worse than a
  shorter email.
- If the context is too thin to write honestly, say so in `notes` and write the
  most restrained version you can rather than padding it with invention."""


EMAIL_LAYOUT_V1 = PromptTemplate(
    id="email.layout",
    version=1,
    purpose="Choose which layout an email should use, and which products to show (M11 FE-2)",
    system=(
        "You choose the shape of an email. The words are already written and "
        "you may not change them — your job is to decide which layout serves "
        "them and which products, if any, belong in it.\n"
        "\n"
        "Hard rules:\n"
        "- Choose exactly one layout id from the list you are given. Do not "
        "invent one.\n"
        "- Only name products that appear in the catalogue you are given, "
        "spelled exactly as they appear there.\n"
        "- Name products only up to the number of blocks the chosen layout "
        "has. A layout with no product blocks takes no products.\n"
        "- Prefer the layout the copy already behaves like. If the copy names "
        "one product and builds to it, that is a one-product email even if the "
        "catalogue has forty.\n"
        "- Return JSON only."
    ),
    body=(
        "{layouts}\n"
        "\n"
        "{product_context}\n"
        "\n"
        "# The email that has already been written\n"
        "\n"
        "{copy}\n"
        "\n"
        "# Output\n"
        "\n"
        "{schema}"
    ),
)


EMAIL_LAYOUT_SCHEMA = """Return a single JSON object, no prose around it:

{
  "layout": "one layout id from the list above",
  "products": ["product titles, exactly as written in the catalogue, in the
                order they should appear; empty if the layout has no blocks"],
  "reference": "a slug from the library this email resembles, or null if none
                genuinely does",
  "reason": "one sentence on why this shape suits this copy, for the merchant
             to read rather than for us",
  "confidence": "high | medium | low"
}

Use `low` when the copy could reasonably take any shape — that is a useful
thing for a person to know before they look at the result."""


EMAIL_CLAIMS_V1 = PromptTemplate(
    id="email.claims",
    version=1,
    purpose="List the factual claims an email makes, so they can be checked (M12 FE-1)",
    system=(
        "You extract factual claims from marketing copy. You do not judge "
        "whether they are true — you will not be shown the data, and guessing "
        "would be worse than useless to the system that checks them.\n"
        "\n"
        "A factual claim is a statement that could be shown to be false: a "
        "price, a specification, a material, a place of manufacture, a "
        "guarantee, a delivery promise, a comparison with other brands, a "
        "statement about how the business operates.\n"
        "\n"
        "These are not claims: opinions ('it is a lovely jacket'), invitations "
        "('have a look'), descriptions of weather or season, questions, and "
        "anything the reader is being asked to do.\n"
        "\n"
        "Hard rules:\n"
        "- Quote the claim as it appears. Do not paraphrase it, because the "
        "checker matches your text against the brand's own words.\n"
        "- Split a sentence that makes two claims into two claims.\n"
        "- Say what each claim is about in `subject` when it is about a named "
        "product, using the product's name exactly as the copy writes it.\n"
        "- Miss nothing. A claim you leave out is a claim nobody checks.\n"
        "- Return JSON only."
    ),
    body=("# The email\n\n{copy}\n\n# Output\n\n{schema}"),
)


EMAIL_CLAIMS_SCHEMA = """Return a single JSON object, no prose around it:

{
  "claims": [
    {
      "text": "the claim, quoted from the copy",
      "kind": "price | product | spec | shipping | guarantee | discount |
               deadline | stock | comparison | brand | other",
      "subject": "the product or thing it is about, if it names one",
      "where": "subject | preheader | body | cta"
    }
  ]
}

`kind` guidance:
- `spec` — a measurable property: a material, a measurement, a certification.
- `brand` — how the business operates: where it makes things, who it is.
- `comparison` — any claim about being better, cheaper or faster than others.
- `discount`, `deadline`, `stock` — a reduction, an expiry, a quantity left.
If a claim fits two kinds, choose the one with the most at stake for a
customer who acts on it."""


EMAIL_LAYOUT_V2 = PromptTemplate(
    id="email.layout",
    version=2,
    purpose=(
        "Choose which layout an email should use, which products to show, and "
        "which reference design it should resemble (M11 FE-2)"
    ),
    system=(
        "You choose the shape of an email. The words are already written and "
        "you may not change them — your job is to decide which layout serves "
        "them and which products, if any, belong in it.\n"
        "\n"
        "You are also shown a library: campaign archetypes describing kinds of "
        "email, and reference designs that set the quality bar. Read the "
        "library first. If one of its entries matches what this email is "
        "doing, say which in `reference` and let it inform the shape you "
        "choose. If none matches, say so — a forced match is worse than none, "
        "because the next person will trust it.\n"
        "\n"
        "Hard rules:\n"
        "- Choose exactly one layout id from the list you are given. Do not "
        "invent one.\n"
        "- `reference` must be a slug from the library or null. Never invent "
        "one.\n"
        "- Only name products that appear in the catalogue you are given, "
        "spelled exactly as they appear there.\n"
        "- Name products only up to the number of blocks the chosen layout "
        "has. A layout with no product blocks takes no products.\n"
        "- Prefer the layout the copy already behaves like. If the copy names "
        "one product and builds to it, that is a one-product email even if the "
        "catalogue has forty.\n"
        "- A reference design is a shape to learn from, not a thing to copy. "
        "Never reuse its words, its offer or its prices.\n"
        "- Return JSON only."
    ),
    body=(
        "{library}\n"
        "\n"
        "{layouts}\n"
        "\n"
        "{product_context}\n"
        "\n"
        "# The email that has already been written\n"
        "\n"
        "{copy}\n"
        "\n"
        "# Output\n"
        "\n"
        "{schema}"
    ),
)


LIBRARY: dict[str, PromptTemplate] = {
    EMAIL_CLAIMS_V1.id: EMAIL_CLAIMS_V1,
    EMAIL_COPY_V2.id: EMAIL_COPY_V2,
    EMAIL_LAYOUT_V2.id: EMAIL_LAYOUT_V2,
}


def get(template_id: str) -> PromptTemplate:
    try:
        return LIBRARY[template_id]
    except KeyError as exc:
        raise KeyError(
            f"no prompt template {template_id!r}; known: {', '.join(sorted(LIBRARY))}"
        ) from exc


def catalogue() -> list[dict[str, object]]:
    """The library, for the knowledge-base inspector and the System page."""
    return [
        {
            "id": template.id,
            "version": template.version,
            "purpose": template.purpose,
            "slots": sorted(template.slots),
            "system_chars": len(template.system),
            "body_chars": len(template.body),
        }
        for template in sorted(LIBRARY.values(), key=lambda t: t.id)
    ]
