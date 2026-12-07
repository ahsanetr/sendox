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
from sendox_api.models import BrandProfile, Product
from sendox_api.services import brand_context, brand_resolver, copywriter, designer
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
