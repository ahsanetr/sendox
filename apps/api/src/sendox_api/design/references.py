"""Hand-written specs for the reference designs.

These are the golden tests the plan asks for: write the spec by hand, render
it, and compare it with the original. A block that cannot express something
in one of these is a block that is missing, and this file is where that shows
up first.

They are also the few-shot examples the composer will be given — a model
shown three of these composes an email; a model shown a list of block names
produces a headline and a product grid.

Products are referenced by id. Prices, images and variant links come from the
catalogue at render time, which is why nothing here carries a number.
"""

from sendox_api.design.spec import (
    AnnouncementBar,
    Button,
    DarkBannerCta,
    EmailSpec,
    Footer,
    HeroOverlay,
    LetterText,
    LogoHeader,
    ProductGrid2,
    ProductRef,
    UspRow,
)

# Reference 1 of 6. Photo hero with the offer over it, an intro that poses the
# question the grid answers, the two mats, a closing band with the code, the
# reassurance row and the footer.
LOUVERA_FARSDAG = EmailSpec(
    title="Den perfekte gaven til en mann som har alt",
    preview="Håndklær og badematter som oppgraderer badet. Nå 40% på alt hos Louvera.",
    sections=[
        AnnouncementBar(),
        LogoHeader(),
        HeroOverlay(
            image_url="{hero_image}",
            eyebrow="Farsdag 8. november",
            headline="Den perfekte gaven til en mann som har alt",
            body=(
                "Håndklær og badematter som oppgraderer badet. Få 30% rabatt med koden, kun i dag."
            ),
            button=Button(label="Finn gaven", url="https://louvera.no/collections/all"),
            align="bottom",
            backdrop="#2c4235",
        ),
        LetterText(
            eyebrow="30% rabatt på alt",
            heading="Hvilken badematte passer han best?",
            paragraphs=[
                "Velg fra to modeller. Rund eller rektangulær, begge i myk korallfløyel "
                "med 2,3 cm tykt minneskum som former seg etter foten.",
            ],
            align="center",
        ),
        ProductGrid2(
            products=[
                ProductRef(product_id="bolgesten-badematte", meta="40x60, 50x80, 60x110 cm"),
                ProductRef(product_id="bolgesten-rund", meta="60x60, 80x80 cm"),
            ],
            button_label="Handle nå",
        ),
        DarkBannerCta(
            eyebrow="Så lenge lageret rekker",
            headline="Sikre farsdagsgaven i dag",
            body="30% rabatt med koden under. Tilbudet gjelder kun i dag.",
            code="Pappa30",
            button=Button(label="Sikre gaven", url="https://louvera.no/collections/all"),
            pill=True,
        ),
        UspRow(),
        Footer(),
    ],
)

REFERENCES = {"louvera-farsdag": LOUVERA_FARSDAG}
