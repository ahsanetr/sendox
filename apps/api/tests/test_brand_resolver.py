"""One context for both agents, and a record of what each was given.

The questions worth asking are about agreement and visibility. Do the copy
agent and the design agent see the same products, in the same order, with the
products the copy committed to at the front? And when an email comes out
wrong, can anybody tell whether the agent invented something or was never told
it?

Nothing here is brand-specific. The fixtures are a shop with a handful of
products and a Norwegian locale, because the locale is what the ranking is
driven by.
"""

import uuid

import pytest
import sqlalchemy
from fastapi.testclient import TestClient

from sendox_api.config import Settings
from sendox_api.db import get_sessionmaker, tenant_session
from sendox_api.models import BrandProfile, Collection, Product
from sendox_api.services import (
    brand_context,
    brand_resolver,
    copywriter,
    designer,
)
from tests.helpers import first_workspace, register_and_verify

pytestmark = pytest.mark.integration


def _database_up(settings: Settings) -> bool:
    try:
        with get_sessionmaker(settings)() as session:
            session.execute(sqlalchemy.text("SELECT 1"))
        return True
    except sqlalchemy.exc.SQLAlchemyError:
        return False


@pytest.fixture(autouse=True)
def _needs_database(settings: Settings) -> None:
    if not _database_up(settings):
        pytest.skip("Postgres not running — start it with `make up` or `make up-native`")


def _workspace(client: TestClient) -> tuple[uuid.UUID, dict[str, str]]:
    owner = register_and_verify(client, prefix="resolver", workspace_name="Nordlys")
    return uuid.UUID(first_workspace(client, owner)["id"]), owner.auth


def _shop(
    settings: Settings,
    tenant: uuid.UUID,
    *,
    language: str | None = "nb",
    currency: str | None = "NOK",
) -> None:
    """A catalogue of five, and a brand that states its language."""
    titles = [
        ("Dynetrekk i lin", "Sengetøy"),
        ("Hvitt laken i bomull", "Laken"),
        ("Pute i dun", "Puter"),
        ("Ullteppe", "Tepper"),
        ("Vaffelhåndkle", "Håndklær"),
    ]
    with tenant_session(settings, tenant) as session:
        for index, (title, kind) in enumerate(titles):
            session.add(
                Product(
                    tenant_id=tenant,
                    shopify_product_id=str(10_000 + index),
                    title=title,
                    product_type=kind,
                    price=499,
                    currency=currency,
                    handle=title.lower().replace(" ", "-"),
                )
            )
        session.add(
            BrandProfile(
                tenant_id=tenant,
                what_you_sell="Sengetøy i naturmaterialer",
                audience="Folk som sover dårlig",
                language=language,
                currency=currency,
            )
        )
        session.commit()


# ------------------------------------------------------- the one ranked list


def test_both_agents_are_given_the_same_products_in_the_same_order(
    client: TestClient, settings: Settings
) -> None:
    """The reason this module exists. Each agent used to rank the catalogue
    itself, from the same tables with a different focus string, so the email
    could talk about one product and show another."""
    tenant, _ = _workspace(client)
    _shop(settings, tenant)

    with tenant_session(settings, tenant) as session:
        context = brand_resolver.resolve(session, tenant, focus="salget på laken")

        for_copy = copywriter.product_block(context)
        for_design = designer.catalogue_block(context)

    assert context.titles[0] == "Hvitt laken i bomull"
    for title in context.titles:
        assert title in for_copy, title
        assert title in for_design, title


def test_a_product_the_copy_named_is_pinned_to_the_front(
    client: TestClient, settings: Settings
) -> None:
    """A design can only place a product it is shown. Leaving the named
    product to out-score the rest is how it fell off the end of the list."""
    tenant, _ = _workspace(client)
    _shop(settings, tenant)

    with tenant_session(settings, tenant) as session:
        # A focus that says nothing about the named product, so only the
        # pinning can put it first.
        context = brand_resolver.resolve(
            session, tenant, focus="nye farger i tepper", named=["Vaffelhåndkle"], limit=3
        )

    assert context.titles[0] == "Vaffelhåndkle"
    assert len(context.titles) == 3


def test_the_ranking_is_driven_by_the_brands_language(
    client: TestClient, settings: Settings
) -> None:
    """A Norwegian brief against an English stopword list ranked everything
    equally, so the catalogue came back alphabetically."""
    tenant, _ = _workspace(client)
    _shop(settings, tenant)

    with tenant_session(settings, tenant) as session:
        context = brand_resolver.resolve(session, tenant, focus="lag en e-post om salget på puter")

    assert context.language == "nb"
    assert context.titles[0] == "Pute i dun"


def test_an_empty_catalogue_is_reported_rather_than_faked(
    client: TestClient, settings: Settings
) -> None:
    tenant, _ = _workspace(client)

    with tenant_session(settings, tenant) as session:
        context = brand_resolver.resolve(session, tenant, focus="anything")

        assert context.products == ()
        assert context.catalogue_size == 0
        assert "products" in context.missing()
        assert "None imported" in copywriter.product_block(context)
        assert "Empty" in designer.catalogue_block(context)


def test_the_shown_count_is_of_the_whole_catalogue(client: TestClient, settings: Settings) -> None:
    """The agent is told it is seeing a subset, or it writes as though the
    shop sells five things."""
    tenant, _ = _workspace(client)
    _shop(settings, tenant)

    with tenant_session(settings, tenant) as session:
        context = brand_resolver.resolve(session, tenant, focus="laken", limit=2)

    assert context.catalogue_size == 5
    assert "2 of 5 products shown" in copywriter.product_block(context)
    assert "2 of 5 products shown" in designer.catalogue_block(context)


# ------------------------------------------------------------- the handover


def test_the_handover_records_what_the_agent_was_actually_given(
    client: TestClient, settings: Settings
) -> None:
    """The first thing to read when an email is wrong: it separates "the agent
    made it up" from "the agent was never told"."""
    tenant, _ = _workspace(client)
    _shop(settings, tenant)

    with tenant_session(settings, tenant) as session:
        context = brand_resolver.resolve(
            session, tenant, focus="salget på laken", named=["Hvitt laken i bomull"]
        )
        handover = brand_resolver.handed_to(context, "copywriter")

    assert handover.agent == "copywriter"
    assert handover.language == "nb"
    assert handover.currency == "NOK"
    assert handover.products[0] == "Hvitt laken i bomull"
    assert handover.named == ["Hvitt laken i bomull"]
    assert handover.catalogue_size == 5
    # Where each brand field came from, because the first question about a bad
    # email is whether the brand said that or we inferred it.
    assert handover.brand_sources["what_you_sell"] == "merchant"
    assert handover.brand_sources["language"] == "merchant"


def test_every_agent_that_reads_the_context_leaves_a_record(
    client: TestClient, settings: Settings
) -> None:
    tenant, _ = _workspace(client)
    _shop(settings, tenant)

    with tenant_session(settings, tenant) as session:
        context = brand_resolver.resolve(session, tenant, focus="laken")
        brand_resolver.handed_to(context, "copywriter")
        brand_resolver.handed_to(context, "design")

    assert [h.agent for h in context.handovers] == ["copywriter", "design"]
    # The same facts, so a difference between two agents' emails is not a
    # difference in what they knew.
    assert context.handovers[0].products == context.handovers[1].products


def test_what_is_missing_is_named_rather_than_guessed(
    client: TestClient, settings: Settings
) -> None:
    """A brand with no stated locale must not acquire one. A guessed currency
    would make the claim checker confidently wrong about money."""
    tenant, _ = _workspace(client)
    _shop(settings, tenant, language=None, currency=None)

    with tenant_session(settings, tenant) as session:
        context = brand_resolver.resolve(session, tenant, focus="laken")
        handover = brand_resolver.handed_to(context, "copywriter")

    assert context.where.language is None
    assert "language" in handover.missing
    assert "tone" in handover.missing, "the unanswered onboarding question"
    assert "products" not in handover.missing


def test_the_handover_is_a_summary_and_not_the_prompt(
    client: TestClient, settings: Settings
) -> None:
    """It has to be short enough to log on every generation and to diff
    between two runs of the same brief."""
    tenant, _ = _workspace(client)
    _shop(settings, tenant)

    with tenant_session(settings, tenant) as session:
        context = brand_resolver.resolve(session, tenant, focus="x" * 500)
        handover = brand_resolver.handed_to(context, "copywriter")

    assert len(handover.as_dict()["focus"]) == 200


# ------------------------------------------------- the locale in the context


def test_the_composed_context_carries_the_whole_locale(
    client: TestClient, settings: Settings
) -> None:
    """Not just the chosen values: the signals that lost too, so the Brand
    screen can show a theme and a platform disagreeing.

    This was silently empty for a day — `meta` was rebuilt further down
    `compose` and took the locale with it — and nothing noticed, because
    nothing asked.
    """
    tenant, _ = _workspace(client)
    _shop(settings, tenant)

    with tenant_session(settings, tenant) as session:
        context = brand_resolver.resolve(session, tenant, focus="laken")

    found = context.brand["meta"]["locale"]

    assert found["language"] == "nb"
    assert found["currency"] == "NOK"
    assert found["sources"]["language"] == brand_context.MERCHANT


# ------------------------------------------- one entry per thing, not per row


def _colourways(settings: Settings, tenant: uuid.UUID) -> None:
    """Eight rows that are one sheet set, and two that are not."""
    with tenant_session(settings, tenant) as session:
        for index, colour in enumerate(
            ["Isblå", "Mokka", "Morell", "Oliven", "Salvie", "Sollys", "Syrin", "Havre"]
        ):
            session.add(
                Product(
                    tenant_id=tenant,
                    shopify_product_id=f"20{index}",
                    title=f"Formsydd laken - {colour}",
                    product_type="Laken",
                    price=499.0 + index,
                    currency="NOK",
                    compare_at_price=699.0 if index == 2 else None,
                    on_sale=index == 2,
                    options={"Farge": [colour]},
                    variants=[{"id": f"v{index}", "options": {"Farge": colour}}],
                )
            )
        for index, title in enumerate(["Ullteppe", "Pute i dun"]):
            session.add(
                Product(
                    tenant_id=tenant,
                    shopify_product_id=f"30{index}",
                    title=title,
                    price=899.0,
                    currency="NOK",
                )
            )
        session.commit()
    with tenant_session(settings, tenant) as session:
        from sendox_api.services import catalogue

        rows = list(session.scalars(sqlalchemy.select(Product)))
        catalogue.assign_families(rows, "nb")
        session.commit()


def test_one_entry_per_family_rather_than_one_per_row(
    client: TestClient, settings: Settings
) -> None:
    """Eight colourways of one sheet set were eight of the twelve slots, and
    the email showed the same pillowcase eight times."""
    tenant, _ = _workspace(client)
    _shop(settings, tenant)
    _colourways(settings, tenant)

    with tenant_session(settings, tenant) as session:
        context = brand_resolver.resolve(session, tenant, focus="salget på laken")

    leads = [product.title for product in context.leads]

    assert len([title for title in leads if title.startswith("Formsydd laken")]) == 1
    assert len(context.titles) > len(leads), "the rows are still there"


def test_the_colours_are_available_to_the_design_rather_than_discarded(
    client: TestClient, settings: Settings
) -> None:
    """A swatch strip needs them. Dropping the siblings would mean the only
    way to show eight colours was eight cards."""
    tenant, _ = _workspace(client)
    _shop(settings, tenant)
    _colourways(settings, tenant)

    with tenant_session(settings, tenant) as session:
        context = brand_resolver.resolve(session, tenant, focus="laken")

    lead = next(p for p in context.leads if p.title.startswith("Formsydd laken"))

    assert len(context.colours_of[lead.title]) == 8
    assert "Isblå" in context.colours_of[lead.title]


def test_the_family_leads_with_the_colour_that_is_reduced(
    client: TestClient, settings: Settings
) -> None:
    tenant, _ = _workspace(client)
    _shop(settings, tenant)
    _colourways(settings, tenant)

    with tenant_session(settings, tenant) as session:
        context = brand_resolver.resolve(session, tenant, focus="salget på laken")

    lead = next(p for p in context.leads if p.title.startswith("Formsydd laken"))

    assert lead.on_sale is True
    assert lead.compare_at_price == 699.0


def test_the_handover_records_the_families_and_the_collection(
    client: TestClient, settings: Settings
) -> None:
    tenant, _ = _workspace(client)
    _shop(settings, tenant)
    _colourways(settings, tenant)
    with tenant_session(settings, tenant) as session:
        session.add(
            Collection(
                tenant_id=tenant,
                shopify_collection_id="c1",
                title="Laken",
                handle="laken",
                url="https://shop.example/collections/laken",
                product_ids=[f"20{i}" for i in range(8)],
                product_count=8,
            )
        )
        session.commit()

    with tenant_session(settings, tenant) as session:
        context = brand_resolver.resolve(session, tenant, focus="salget på laken")
        handover = brand_resolver.handed_to(context, "copywriter")

    assert context.collection is not None
    assert handover.collection == "https://shop.example/collections/laken"
    laken = next(f for f in handover.families if f["lead"].startswith("Formsydd laken"))
    assert len(laken["colours"]) == 8


def test_an_email_about_no_collection_points_at_none(
    client: TestClient, settings: Settings
) -> None:
    tenant, _ = _workspace(client)
    _shop(settings, tenant)
    with tenant_session(settings, tenant) as session:
        session.add(
            Collection(
                tenant_id=tenant,
                shopify_collection_id="c2",
                title="Håndklær",
                url="https://shop.example/collections/handklaer",
                product_ids=["999"],
                product_count=1,
            )
        )
        session.commit()

    with tenant_session(settings, tenant) as session:
        context = brand_resolver.resolve(session, tenant, focus="en melding om leveringstid")

    assert context.collection is None


# ------------------------------------- what the catalogue adds up to, for claims


def test_the_evidence_knows_what_the_catalogue_adds_up_to(
    client: TestClient, settings: Settings
) -> None:
    """The counts a claim like "17 farger" is checked against are counted from
    the rows, over families, by the thing that gathers evidence — so this is
    the test that the arithmetic is the implementation's and not a fixture's.
    """
    from sendox_api.services import claim_check

    tenant, _ = _workspace(client)
    _shop(settings, tenant)
    _colourways(settings, tenant)

    with tenant_session(settings, tenant) as session:
        # A second family, of a different size. Two families are what tell
        # "how many colours of this one" apart from "how many in total", and
        # with one family every way of counting gives the same answer.
        for index, colour in enumerate(["Isblå", "Natur", "Kull"]):
            session.add(
                Product(
                    tenant_id=tenant,
                    shopify_product_id=f"40{index}",
                    title=f"Vaffelhåndkle - {colour}",
                    price=299.0,
                    currency="NOK",
                )
            )
        session.add(
            Collection(
                tenant_id=tenant,
                shopify_collection_id="c9",
                title="Laken",
                url="https://shop.example/collections/laken",
                product_ids=[f"20{i}" for i in range(8)],
                product_count=37,
            )
        )
        session.commit()
    with tenant_session(settings, tenant) as session:
        from sendox_api.services import catalogue

        catalogue.assign_families(list(session.scalars(sqlalchemy.select(Product))), "nb")
        session.commit()

    with tenant_session(settings, tenant) as session:
        evidence = claim_check.gather(session)

    # Eight colourways of the sheet set and three of the towel, one of which
    # is a colour the sheet also comes in. So the catalogue has ten distinct
    # colours and eleven colourways, and a brand may truthfully say either —
    # a checker that allowed only one reading would block a defensible
    # sentence, which is not its job.
    assert {3, 8, 10, 11} <= evidence.colour_counts, sorted(evidence.colour_counts)
    # What the shop says a collection holds is sayable, because the agent is
    # shown it.
    assert 37 in evidence.product_counts
    # Every row counted, and the one that is reduced.
    assert evidence.stocked == 18
    assert evidence.on_sale == 1
    assert evidence.cheapest == 299.0


# --------------------------------------------- the colours a strip may draw


def test_a_colour_the_merchant_set_is_never_read_again(
    client: TestClient, settings: Settings
) -> None:
    """They are looking at the product; we are looking at a photograph of it.
    A crawl that overwrote their correction would be worse than having no
    colour at all."""
    from sendox_api.services import swatch

    tenant, _ = _workspace(client)
    _shop(settings, tenant)
    _colourways(settings, tenant)

    with tenant_session(settings, tenant) as session:
        # It has a photograph, so the sampler *could* read it. Without one the
        # row is skipped for want of an image and the test proves nothing.
        has_photo = session.scalars(
            sqlalchemy.select(Product).where(Product.family_variant == "Isblå")
        ).one()
        has_photo.image_url = "https://cdn.example/isbla.jpg"
        swatch.correct(session, tenant, title="Formsydd laken - Isblå", hex_value="#87ADC5")
        session.commit()

    with tenant_session(settings, tenant) as session:
        row = session.scalars(
            sqlalchemy.select(Product).where(Product.family_variant == "Isblå")
        ).first()

        assert row is not None
        assert row.swatch_hex == "#87adc5"
        assert row.swatch_source == "merchant"
        assert row.swatch_confidence == 1.0
        assert row.swatch_trusted
        # And the sampler leaves it alone.
        import asyncio

        tally = asyncio.run(swatch.read_colours(session, tenant))

        assert tally["looked"] == 0, "the merchant's own colour was looked at again"
        assert row.swatch_hex == "#87adc5"


def test_a_colour_that_is_not_a_hex_is_refused(client: TestClient, settings: Settings) -> None:
    from sendox_api.services import swatch

    tenant, _ = _workspace(client)
    _shop(settings, tenant)
    _colourways(settings, tenant)

    with tenant_session(settings, tenant) as session:
        for wrong in ("isblå", "#fff", "rgb(1,2,3)", "87adc5"):
            with pytest.raises(ValueError):
                swatch.correct(session, tenant, title="Formsydd laken - Isblå", hex_value=wrong)


def test_dots_are_drawn_for_known_colours_and_the_rest_are_counted(
    client: TestClient, settings: Settings
) -> None:
    """A dot for every colour somebody is sure of, at most six, and "+N" for
    the colourways with none: honest about how many there are."""
    from sendox_api.design import blocks, renderer
    from sendox_api.design.kit import BrandKit

    tenant, _ = _workspace(client)
    _shop(settings, tenant)
    _colourways(settings, tenant)
    kit = BrandKit(name="Nordlys")

    with tenant_session(settings, tenant) as session:
        rows = list(
            session.scalars(
                sqlalchemy.select(Product).where(Product.family_key == "Formsydd laken")
            )
        )
        lead = rows[0]

        # Nothing read yet: names, no dots.
        dots, names = designer._swatches_for(lead, rows, kit)
        assert dots == []
        assert len(names) == 8

        # One colour known: its dot, and the other seven counted after it.
        rows[0].swatch_hex = "#87adc5"
        rows[0].swatch_confidence = 0.9
        rows[0].swatch_source = "sampled"
        session.flush()
        dots, names = designer._swatches_for(lead, rows, kit)
        assert len(dots) == 1 and len(names) == 8
        card = renderer.Product(title="Laken", url="u", swatches=dots, colour_names=names)
        assert "#87adc5" in blocks._swatches(kit, card) and "+7" in blocks._swatches(kit, card)

        # All of them known: dots.
        for index, row in enumerate(rows):
            row.swatch_hex = f"#{index:02x}aabb"
            row.swatch_confidence = 0.8
            row.swatch_source = "sampled"
        session.flush()
        dots, names = designer._swatches_for(lead, rows, kit)
        assert len(dots) == len(names) == 8
        # Six dots at most, and the other two counted.
        card = renderer.Product(title="Laken", url="u", swatches=dots, colour_names=names)
        markup = blocks._swatches(kit, card)
        assert markup.count("border-radius:50%") == blocks.MAX_DOTS and "+2" in markup


def test_a_colour_nobody_is_sure_of_is_not_drawn(client: TestClient, settings: Settings) -> None:
    from sendox_api.design.kit import BrandKit

    tenant, _ = _workspace(client)
    _shop(settings, tenant)
    _colourways(settings, tenant)

    with tenant_session(settings, tenant) as session:
        rows = list(
            session.scalars(
                sqlalchemy.select(Product).where(Product.family_key == "Formsydd laken")
            )
        )
        for index, row in enumerate(rows):
            # Distinct, so that drawing them would produce eight dots: one
            # repeated colour collapses to a single dot and the strip would
            # be dropped for the wrong reason.
            row.swatch_hex = f"#80{index:02x}5d"
            row.swatch_confidence = 0.2  # a photograph of a made bed
            row.swatch_source = "sampled"
        session.flush()

        dots, names = designer._swatches_for(rows[0], rows, BrandKit(name="Nordlys"))

    assert dots == []
    assert len(names) == 8, "the colours are still named"


# ------------------------------------- what the brand calls itself in an email


def test_an_email_signs_itself_with_the_shops_name_not_the_workspaces(
    client: TestClient, settings: Settings
) -> None:
    """A workspace name is an internal label. "Bosant (real)" is what the
    operator called their sandbox, and every email it built signed itself
    "BOSANT (REAL)" — which the design critic flagged twice as an unfinished
    placeholder before anyone noticed it was the workspace name."""
    from sendox_api.design import derive
    from sendox_api.services import brand_profile, locale

    tenant, _ = _workspace(client)
    _shop(settings, tenant)

    with tenant_session(settings, tenant) as session:
        before = derive.derive(session, tenant)
        assert before.name == "Nordlys", "the workspace name, for want of anything better"

        brand_profile.record_locale(
            session, tenant, locale.Locale(display_name="Bosant", language="nb")
        )
        session.commit()

    with tenant_session(settings, tenant) as session:
        after = derive.derive(session, tenant)

    assert after.name == "Bosant"
    assert "Bosant" in after.footer_note
    assert after.legal == "Bosant"


def test_the_merchants_own_name_wins_over_the_shops(client: TestClient, settings: Settings) -> None:
    from sendox_api.design import derive
    from sendox_api.services import brand_profile, locale

    tenant, _ = _workspace(client)
    _shop(settings, tenant)

    with tenant_session(settings, tenant) as session:
        brand_profile.record_locale(session, tenant, locale.Locale(display_name="Bosant AS"))
        brand_profile.update_profile(session, tenant, display_name="Bosant")
        session.commit()

    with tenant_session(settings, tenant) as session:
        assert derive.derive(session, tenant).name == "Bosant"


def test_a_workspace_crawled_before_this_gets_its_name_from_what_was_read(
    client: TestClient, settings: Settings
) -> None:
    """No network: the shop's own name has been in `site_facts` since the
    guided crawl shipped and was simply never read into the locale."""
    from sendox_api.services import brand_profile

    tenant, _ = _workspace(client)
    _shop(settings, tenant)

    with tenant_session(settings, tenant) as session:
        profile = brand_profile.ensure_profile(session, tenant)
        profile.site_facts = {"name": "Bosant", "announcements": []}
        session.commit()

    with tenant_session(settings, tenant) as session:
        assert brand_profile.backfill_display_name(session, tenant) == "Bosant"
        session.commit()

    with tenant_session(settings, tenant) as session:
        assert brand_profile.resolve_locale(session, tenant).display_name == "Bosant"
        # Running it again changes nothing, so it is safe to run over every
        # workspace repeatedly.
        assert brand_profile.backfill_display_name(session, tenant) is None


def test_the_backfill_never_overwrites_what_the_merchant_set(
    client: TestClient, settings: Settings
) -> None:
    from sendox_api.services import brand_profile

    tenant, _ = _workspace(client)
    _shop(settings, tenant)

    with tenant_session(settings, tenant) as session:
        profile = brand_profile.ensure_profile(session, tenant)
        profile.site_facts = {"name": "Bosant AS"}
        brand_profile.update_profile(session, tenant, display_name="Bosant")
        session.commit()

    with tenant_session(settings, tenant) as session:
        assert brand_profile.backfill_display_name(session, tenant) is None
        assert brand_profile.resolve_locale(session, tenant).display_name == "Bosant"


def test_a_grid_never_leaves_a_card_on_a_row_of_its_own(
    client: TestClient, settings: Settings
) -> None:
    """Five is completed to six from the same kind of product, or cut to four."""
    from sendox_api.design.spec import EmailSpec, GroupedProductGrid, ProductGroup, ProductRef

    tenant, _ = _workspace(client)
    with tenant_session(settings, tenant) as session:
        for index in range(6):
            session.add(
                Product(
                    tenant_id=tenant,
                    shopify_product_id=f"7{index}",
                    title=f"Håndkle {index}",
                    product_type="Håndklær" if index < 4 else "Tepper",
                    price=100.0,
                    currency="NOK",
                    image_url=f"https://shop.test/{index}.jpg",
                )
            )
        session.commit()

    def grid(*ids: str) -> EmailSpec:
        group = ProductGroup(heading="", products=[ProductRef(product_id=i) for i in ids])
        return EmailSpec(title="t", sections=[GroupedProductGrid(groups=[group])])

    with tenant_session(settings, tenant) as session:
        _, resolved = designer._catalogue_for_composer(session, tenant)

        # One short of a pair, and the catalogue has another towel: completed.
        spec = grid("70")
        designer.even_grids(spec, session, resolved)
        assert [ref.product_id for ref in spec.sections[0].groups[0].products] == ["70", "71"]

        # Three is a row of three and is left alone.
        spec = grid("70", "71", "72")
        assert designer.even_grids(spec, session, resolved) == []
        assert len(spec.sections[0].groups[0].products) == 3

        # A lone blanket has another blanket to stand beside.
        spec = grid("74")
        designer.even_grids(spec, session, resolved)
        assert [ref.product_id for ref in spec.sections[0].groups[0].products] == ["74", "75"]
