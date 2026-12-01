"""Fixture kits, for rendering the reference designs only.

**These are not brands the product knows about.** A real workspace gets its
kit from `derive.py`, built out of its own crawled colours, logo and tone.
These two exist so the six reference designs — which are real Louvera and
Bosant emails — can be rendered and compared against the originals, and so
the claim the system rests on can be tested: the same spec rendered with two
kits should look like two different companies.

If a block ever renders these correctly and a derived kit badly, the block is
holding a value it should be reading.

Louvera's numbers are lifted from `louvera-jul.mjml` directly, so a spec
rendered with this kit should be indistinguishable from that file. Bosant's
are read off its own designs: a serif face, warmer neutrals, no italic.
"""

from sendox_api.design.kit import (
    BrandKit,
    ButtonStyle,
    FooterLink,
    Palette,
    Typography,
    Usp,
)

LOUVERA = BrandKit(
    name="Louvera",
    # The dark-on-transparent variant, which is what `brand_identity` files
    # as the mark for a light surface. Louvera also publishes a white one,
    # and picking that by hand is how this fixture first rendered an
    # invisible header.
    logo_url="https://louvera.no/cdn/shop/files/LOUVERA_1.webp?v=1762887724&width=875",
    logo_width="150px",
    site_url="https://louvera.no",
    colors=Palette(
        primary="#1f3a2e",
        on_primary="#ffffff",
        on_primary_muted="#cfd8d2",
        on_primary_faint="#9fb0a6",
        text="#111111",
        body="#222222",
        muted="#555555",
        faint="#666666",
        bg="#ffffff",
        canvas="#f1f1ef",
        tile="#f5f3ee",
        sale="#b4402a",
        was="#8a8a8a",
        button_bg="#000000",
        button_text="#ffffff",
    ),
    type=Typography(
        family="Inter",
        fallback="'Helvetica Neue', Helvetica, Arial, sans-serif",
        google_href=(
            "https://fonts.googleapis.com/css2?family=Inter:ital,wght@0,400;0,500;0,600;"
            "1,400;1,500&display=swap"
        ),
        heading_italic=True,
        heading_tracking="-1px",
    ),
    button=ButtonStyle(),
    announcement="Fri frakt over 1 200 kr · 60 dagers åpent kjøp",
    usps=[
        Usp(lead="Fri frakt", detail="over 1 200 kr"),
        Usp(lead="60 dager", detail="åpent kjøp"),
        Usp(lead="Klarna", detail="del opp betalingen"),
    ],
    footer_links=[
        FooterLink(label="Badematter", url="https://louvera.no/collections/bolgesten-badematter"),
        FooterLink(label="Håndklær", url="https://louvera.no/products/ultramykt-handkle"),
        FooterLink(label="Kontakt", url="https://louvera.no/pages/contact"),
    ],
    footer_note="Du får denne e-posten fordi du har meldt deg på nyhetsbrevet fra Louvera.",
    legal="© 2026 Louvera AS",
    swatch_map={
        "Skogsgrønn": "#243830",
        "Beige": "#cdb9a0",
        "Marineblå": "#1f2a4a",
        "Brun": "#6b4a36",
        "Korall": "#e07a65",
        "Turkis": "#8fc5c2",
        "Hvit": "#f4f2ee",
        "Mørk grå": "#4b4d50",
        "Svart": "#161616",
        "Lys grå": "#c9c8c4",
    },
    voice="Direct, warm, Norwegian. Short sentences. No exclamation marks.",
)

# Serif, warmer, no italic. Everything that makes it a different company is
# in this object and nowhere else.
BOSANT = BrandKit(
    name="Bosant",
    logo_url=None,
    site_url="https://bosant.no",
    colors=Palette(
        primary="#1c1c1c",
        on_primary="#ffffff",
        on_primary_muted="#d6d2cc",
        on_primary_faint="#9b958d",
        text="#171310",
        body="#2a2522",
        muted="#6b635c",
        faint="#857c74",
        bg="#ffffff",
        canvas="#efece7",
        tile="#f4f1ec",
        sale="#8c3b2e",
        was="#9a938c",
        button_bg="#2c2724",
        button_text="#ffffff",
    ),
    type=Typography(
        family="Playfair Display",
        fallback="Georgia, 'Times New Roman', Times, serif",
        google_href=(
            "https://fonts.googleapis.com/css2?family=Playfair+Display:wght@400;500;600"
            "&display=swap"
        ),
        # The serif carries the character, so the headings stay upright.
        heading_italic=False,
        heading_tracking="-0.3px",
        hero_size="38px",
        heading_size="28px",
        eyebrow_tracking="3px",
    ),
    button=ButtonStyle(
        radius="0",
        inner_padding="15px 26px",
        letter_spacing="1.5px",
        closing_radius="0",
        closing_inner_padding="16px 44px",
    ),
    announcement="Kjøp 2+, spar 40%",
    usps=[
        Usp(lead="Rask levering", detail="1-3 virkedager"),
        Usp(lead="30 dagers", detail="åpent kjøp"),
        Usp(lead="Norsk", detail="kundeservice"),
    ],
    footer_links=[
        FooterLink(label="Sengetøy", url="https://bosant.no/collections/sengetoy"),
        FooterLink(label="Laken", url="https://bosant.no/collections/laken"),
        FooterLink(label="Kontakt", url="https://bosant.no/pages/kontakt"),
    ],
    footer_note="Du får denne e-posten fordi du har meldt deg på nyhetsbrevet fra Bosant.",
    legal="© 2026 Bosant",
    swatch_map={
        "Svart": "#1a1a1a",
        "Rød": "#8f2d2d",
        "Lilla": "#6c5a7a",
        "Pastellgul": "#e8dcae",
        "Dyp grå": "#55514e",
        "Skogsgrønn": "#39493f",
        "Hvit": "#f6f4f0",
    },
    voice="Quiet, considered, Norwegian. Serif formality without stiffness.",
)

REFERENCE_KITS = {"louvera": LOUVERA, "bosant": BOSANT}
