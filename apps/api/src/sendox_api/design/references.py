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
    ClosingCta,
    CodeBox,
    DarkBannerCta,
    EmailSpec,
    FinePrint,
    Footer,
    GroupedProductGrid,
    HeroOverlay,
    IconUspRow,
    LetterText,
    LifestyleImage,
    LogoHeader,
    NumberedSteps,
    ProductCardStack,
    ProductGrid2,
    ProductGrid3,
    ProductGroup,
    ProductRef,
    SectionIntro,
    SwatchStrip,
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

# Reference 2 of 6. A long sale, stacked one product per row so every price
# stays legible, with the terms restated at the close.
LOUVERA_BLACK_MONTH = EmailSpec(
    title="The biggest sale of the year is underway",
    preview="40% off bestsellers, while supplies last.",
    sections=[
        AnnouncementBar(text="Black Month is ongoing now"),
        LogoHeader(),
        HeroOverlay(
            image_url="{hero_image}",
            headline="The biggest of the year sale is underway!",
            body="40% off bestsellers, while supplies last.",
            button=Button(label="See the offers", url="https://louvera.no/collections/all"),
            align="top",
            height="420px",
        ),
        SectionIntro(
            heading="Real comfort, at a lower price.",
            body="Makes the bathroom warmer and everyday life softer.",
        ),
        ProductCardStack(
            products=[
                ProductRef(product_id="ball-stone-bath-mat"),
                ProductRef(product_id="wave-stone-round"),
                ProductRef(product_id="ultrasoft-towel"),
            ],
            badge="-40%",
            link_label="Shop",
        ),
        ClosingCta(
            heading="You get 40% off everything",
            body="The discount applies to all products at Louvera. We are extending "
            "purchase to 60 days, so these are perfect as Christmas gifts.",
            button=Button(label="Shop now", url="https://louvera.no/collections/all"),
            pill=False,
        ),
        FinePrint(
            text="We also have news and colours coming, so stay tuned in the next few weeks."
        ),
        Footer(),
    ],
)

# Reference 3 of 6. Members-first access: the content is a code and the three
# steps to use it. No products, because showing the range spends the exclusivity.
LOUVERA_VIP = EmailSpec(
    title="The shop is open for you",
    preview="Black Month starts now. Get 40% off everything, before everyone else.",
    sections=[
        LogoHeader(),
        HeroOverlay(
            image_url="{hero_image}",
            eyebrow="VIP access",
            headline="The shop is open for you",
            body="Black Month starts now. Get 40% off everything, before everyone else.",
            align="top",
            height="520px",
        ),
        CodeBox(label="Your password", code="VIP26"),
        ClosingCta(
            heading="The password works from now until Sunday",
            button=Button(label="Unlock the shop", url="https://louvera.no/vip"),
            pill=True,
        ),
        NumberedSteps(
            heading="How you get in",
            steps=[
                "Press the button.",
                "Enter VIP26 on the locked page.",
                "Shop with 40% off everything.",
            ],
            style="band",
        ),
        DarkBannerCta(
            headline="Shop with 40% off now",
            body="Your password is VIP26. Enter it on the locked page. "
            "The shop opens for everyone on Sunday.",
            button=Button(label="Shop with 40% now", url="https://louvera.no/vip"),
            pill=False,
        ),
        Footer(),
    ],
)

# Reference 4 of 6. A letter. Plain on purpose: the moment it gets a card
# border it stops reading as something a person wrote.
LOUVERA_EARLY_ACCESS = EmailSpec(
    title="You get early access",
    preview="1 November the year's biggest sale starts, and you are already signed up.",
    sections=[
        LogoHeader(),
        HeroOverlay(
            image_url="{hero_image}",
            eyebrow="Members only",
            headline="You get early access",
            body="1 November the year's biggest sale starts. As a newsletter member "
            "you shop the evening before everyone else.",
            align="bottom",
            height="460px",
        ),
        LetterText(
            paragraphs=[
                "Hello,",
                "1.11 starts the year's biggest sale, and you are already signed up.",
            ],
            align="left",
        ),
        LetterText(
            paragraphs=["As a newsletter member you get everything first:"],
            bullets=[
                "access the evening before everyone else, Saturday 31.10 at 18",
                "the year's best prices at Louvera",
                "the chance to secure your favourite colours before they sell out",
                "news about new launches",
            ],
            align="left",
        ),
        LetterText(
            paragraphs=[
                "Get your wish list ready, and we will keep you posted as it gets closer.",
                "We look forward to sharing this with you.",
            ],
            button=Button(
                label="Find your favourites now", url="https://louvera.no/collections/all"
            ),
            align="left",
        ),
        Footer(),
    ],
)

# Reference 5 of 6. A mechanic that needs explaining, then the products it
# applies to. The rule comes before the grid, or the reader has already priced
# one item and decided.
LOUVERA_MIX_MATCH = EmailSpec(
    title="Buy 2+, save 40%",
    preview="On all products. Mix and match across the range.",
    sections=[
        AnnouncementBar(text="Buy 2+, save 40%"),
        LogoHeader(),
        HeroOverlay(
            image_url="{hero_image}",
            eyebrow="Mix & match",
            headline="Buy 2+, save 40%",
            body="On all products.",
            button=Button(label="Find your favourites", url="https://louvera.no/collections/all"),
            align="bottom",
            height="430px",
        ),
        SectionIntro(eyebrow="Most popular set", heading="Bath mat + towel in beige"),
        ProductGrid2(
            products=[
                ProductRef(product_id="bolgesten-badematte"),
                ProductRef(product_id="ultrasoft-towel"),
            ],
            joiner="+",
            button_label="Shop now",
        ),
        SectionIntro(
            eyebrow="Mix & match",
            heading="Buy 2+, save 40%",
            body="Mats and towels come in the same 10 colours. Put together two in "
            "the same colour or in contrast, and get 40% off.",
        ),
        NumberedSteps(
            heading="It is this simple",
            steps=[
                "Choose at least 2 products",
                "Mix colours and sizes",
                "40% comes off at checkout",
            ],
            style="band",
        ),
        SectionIntro(heading="Choose your favourites"),
        ProductGrid3(
            products=[
                ProductRef(product_id="bolgesten-badematte"),
                ProductRef(product_id="bolgesten-rund"),
                ProductRef(product_id="ultrasoft-towel"),
            ],
            button_label="Shop now",
        ),
        SwatchStrip(
            heading="Same colour. Same softness.",
            body="Towels come in exactly the same colours as the bath mats.",
            product=ProductRef(product_id="bolgesten-badematte"),
        ),
        DarkBannerCta(
            eyebrow="While stocks last",
            headline="Mix & Match",
            body="Buy 2+, save 40% — the offer ends soon.",
            button=Button(label="Shop now, save 40%", url="https://louvera.no/collections/all"),
            pill=True,
        ),
        Footer(),
    ],
)

# Reference 6 of 6. A large range made navigable by grouping it into colours,
# with the conditions directly under the call to action rather than buried.
BOSANT_ARKIVSALG = EmailSpec(
    title="Archive sale: up to 60% off",
    preview="Outgoing shades, now at our lowest prices.",
    sections=[
        LogoHeader(),
        SectionIntro(
            heading="Archive sale: Save 60%",
            body="Outgoing shades, now at our lowest prices.",
        ),
        ClosingCta(
            heading="",
            button=Button(label="See the archive sale", url="https://bosant.no/collections/arkiv"),
            pill=False,
        ),
        FinePrint(text="The archive sale cannot be combined with Mix & Match."),
        LifestyleImage(image_url="{hero_image}", alt="Bedroom in lilac bamboo bedding"),
        SectionIntro(
            body="Black, Red, Pastel yellow and Lilac are being phased out and will not "
            "return. Last chance to secure your favourite.",
        ),
        GroupedProductGrid(
            groups=[
                ProductGroup(
                    heading="Black",
                    products=[
                        ProductRef(product_id="svart-sengesett"),
                        ProductRef(product_id="svart-putetrekk"),
                        ProductRef(product_id="svart-laken"),
                        ProductRef(product_id="svart-sovemaske"),
                    ],
                ),
                ProductGroup(
                    heading="Red",
                    products=[
                        ProductRef(product_id="rod-sengesett"),
                        ProductRef(product_id="rod-putetrekk"),
                        ProductRef(product_id="rod-laken"),
                        ProductRef(product_id="rod-sovemaske"),
                    ],
                ),
            ]
        ),
        IconUspRow(),
        Footer(),
    ],
)

REFERENCES = {
    "louvera-farsdag": LOUVERA_FARSDAG,
    "louvera-black-month": LOUVERA_BLACK_MONTH,
    "louvera-vip-password": LOUVERA_VIP,
    "louvera-early-access": LOUVERA_EARLY_ACCESS,
    "louvera-mix-match": LOUVERA_MIX_MATCH,
    "bosant-arkivsalg": BOSANT_ARKIVSALG,
}
