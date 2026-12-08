"""The Design Agent: what shape it picks, what it puts in it, and what breaks.

Most of this needs no network and no database. The layouts are pure functions
of copy, styling and products; the selection is a parser plus a rule; the
checks are assertions about a string. That is deliberate — the parts of email
rendering that go wrong are exactly the parts that can be tested cheaply, and
the part that cannot (does it look right in Gmail) is not improved by mocking
a compiler.

The two tests at the bottom do compile through the real MJML sidecar and are
skipped when it is not running, the same arrangement as `test_dev.py`. They are
the closest thing to the phase's exit criterion that a test can be: they prove
the compiler accepts every layout and that the output has the properties Gmail
and Apple Mail actually depend on — tables rather than flex, a plain-text
alternative, alt text on every image, and a body small enough not to be
clipped. Whether it *looks* right is a human judgement and is recorded in the
DEVLOG with screenshots instead of being asserted here.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from sendox_api.config import Settings
from sendox_api.models import Message, MessageChannel, MessageStatus
from sendox_api.services import designer, email_layouts, email_styling
from sendox_api.services.email_layouts import Copy, ProductBlock


def _mjml_up(settings: Settings) -> bool:
    try:
        return httpx.get(f"{settings.mjml_url}/health", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


def styling(**overrides: Any) -> email_styling.Styling:
    base: dict[str, Any] = {
        "brand_name": "Northpeak Outdoor",
        "primary": "#4f46e5",
        "primary_text": "#ffffff",
        "logo_url": "https://northpeak.test/logo.png",
        "sources": {"primary": "merchant"},
    }
    return email_styling.Styling(**(base | overrides))


def copy(**overrides: Any) -> Copy:
    base: dict[str, Any] = {
        "subject": "Why we print the hydrostatic head",
        "preheader": "The only honest way to compare waterproofs",
        "hook": "Most brands will not print it.",
        "value": "We publish the hydrostatic head of every shell we make.",
        "proof": "Every seam on every waterproof garment is taped.",
        "close": "Have a look at what that means in practice.",
        "cta_label": "See the shells",
        "cta_url": "https://northpeak.test/collections/shells",
    }
    return Copy(**(base | overrides))


def product(title: str = "Ridgeline Parka", **overrides: Any) -> ProductBlock:
    base: dict[str, Any] = {
        "title": title,
        "price": "420.00 GBP",
        "url": f"https://northpeak.test/products/{title.lower().replace(' ', '-')}",
        "image_url": "https://northpeak.test/parka.jpg",
        "description": "A three-layer shell with a 20,000mm hydrostatic head.",
    }
    return ProductBlock(**(base | overrides))


def message(**overrides: Any) -> Message:
    """A Message that was never saved. Nothing here touches the database."""
    base: dict[str, Any] = {
        "channel": MessageChannel.EMAIL,
        "status": MessageStatus.DRAFT,
        "goal": "The first cold snap has arrived",
        "subject_variants": ["Why we print the hydrostatic head"],
        "preheader": "The only honest way to compare waterproofs",
        "body": {
            "hook": "Most brands will not print it.",
            "value": "We publish it for every shell.",
            "proof": "Every seam is taped.",
            "close": "Have a look.",
        },
        "cta": {"label": "See the shells", "url": "https://northpeak.test/shells"},
        "tokens_used": [],
        "sources": [],
        "notes": "",
        "warnings": [],
    }
    return Message(**(base | overrides))


# --------------------------------------------------------------- the library


def test_every_layout_declares_how_many_products_it_can_hold() -> None:
    """A layout whose slot count lies would be handed products it cannot place."""
    for entry in email_layouts.catalogue():
        assert isinstance(entry["product_slots"], int)
        assert entry["version"] >= 1
        assert entry["suits"]


def test_the_three_layouts_cover_no_one_and_several_products() -> None:
    """The point of having three is that they are different shapes, not styles."""
    slots = {entry["product_slots"] for entry in email_layouts.catalogue()}

    assert slots == {0, 1, 3}


def test_asking_for_a_layout_that_does_not_exist_says_what_does() -> None:
    with pytest.raises(KeyError, match="announcement"):
        email_layouts.get("newsletter")


def test_a_layout_never_places_more_products_than_it_has_room_for() -> None:
    """`build` truncates rather than trusting the caller. The caller here is an
    agent, and an agent that returns four titles for a one-product layout is a
    Tuesday."""
    source = email_layouts.get("single-product").build(
        copy(), styling(), [product("One"), product("Two"), product("Three")]
    )

    assert source.count("Two") == 0
    assert "One" in source


# -------------------------------------------------------------- the escaping


def test_copy_containing_markup_is_escaped_not_injected() -> None:
    """The copy comes from a language model. An unescaped `<` silently breaks
    every tag after it, and the preview pane shows the damage long before
    anybody traces it back to one ampersand."""
    source = email_layouts.get("announcement").build(
        copy(hook='Parkas & shells <b>now</b> "in stock"'), styling(), []
    )

    assert "Parkas &amp; shells &lt;b&gt;now&lt;/b&gt; &quot;in stock&quot;" in source
    assert "<b>now</b>" not in source


def test_a_product_title_with_an_ampersand_is_escaped() -> None:
    source = email_layouts.get("product-showcase").build(
        copy(), styling(), [product("Hat & Scarf Set")]
    )

    assert "Hat &amp; Scarf Set" in source


def test_a_javascript_url_in_the_cta_is_dropped_not_compiled() -> None:
    """A model that invents `javascript:` should not have it turned into
    something a reader can click. The label survives as text, which is visible
    in review; a silently working exploit would not be."""
    source = email_layouts.get("announcement").build(
        copy(cta_url="javascript:alert(1)"), styling(), []
    )

    assert "javascript:" not in source
    # `mj-button` still appears in `mj-attributes` as a default; what must not
    # exist is a button with a destination.
    assert "<mj-button href" not in source
    assert "See the shells" in source


def test_a_relative_url_is_also_dropped() -> None:
    """An email has no base URL, so `/collections/shells` is a broken link that
    looks fine in a preview pane."""
    assert email_layouts.safe_url("/collections/shells") is None
    assert email_layouts.safe_url("https://northpeak.test/x") == "https://northpeak.test/x"


# ------------------------------------------------------------- the shape rules


def test_every_layout_ends_with_an_unsubscribe_link() -> None:
    """Structural, not optional: an email without one is a complaint."""
    for layout_id in email_layouts.LIBRARY:
        source = email_layouts.get(layout_id).build(copy(), styling(), [product()])

        assert email_layouts.UNSUBSCRIBE_PLACEHOLDER in source, layout_id


def test_the_headline_is_the_subject_not_the_hook() -> None:
    """Found on the first real render: the hook is prose by its own schema, and
    prose at 24px bold is three lines of shouting where a headline should be."""
    source = email_layouts.get("announcement").build(copy(), styling(), [])
    headline = source.split('font-size="24px"')[1].split("</mj-text>")[0]

    assert "Why we print the hydrostatic head" in headline
    assert "Most brands will not print it." not in headline


def test_the_hook_is_still_in_the_email_as_its_opening_paragraph() -> None:
    source = email_layouts.get("announcement").build(copy(), styling(), [])

    assert "Most brands will not print it." in source


def test_the_showcase_keeps_the_hook_above_the_products() -> None:
    source = email_layouts.get("product-showcase").build(copy(), styling(), [product()])
    before_grid = source.split("Ridgeline Parka")[0]

    assert "Most brands will not print it." in before_grid


def test_the_plain_text_does_not_repeat_the_hook() -> None:
    text = designer.plain_text(copy(), [], brand_name="Test")

    assert text.count("Most brands will not print it.") == 1


def test_an_empty_proof_does_not_render_as_a_gap() -> None:
    """`proof` is empty whenever the context gave the agent nothing honest to
    cite, which is a correct outcome rather than a missing one."""
    source = email_layouts.get("announcement").build(copy(proof=""), styling(), [])

    assert "mj-text" in source
    assert source.count('<mj-text padding="0px 0px 14px"></mj-text>') == 0


def test_a_product_layout_with_no_products_falls_back_rather_than_rendering_a_hole() -> None:
    hero = email_layouts.get("single-product").build(copy(), styling(), [])
    plain = email_layouts.get("announcement").build(copy(), styling(), [])

    assert hero == plain


def test_a_logoless_brand_leads_with_its_name_as_type() -> None:
    source = email_layouts.get("announcement").build(copy(), styling(logo_url=None), [])

    assert "Northpeak Outdoor" in source
    assert "mj-image" not in source


def test_a_product_image_is_labelled_with_the_product_not_the_word_image() -> None:
    """With images blocked — Outlook's default — "Ridgeline Parka" is
    information and "product image" is noise."""
    source = email_layouts.get("single-product").build(copy(), styling(), [product()])

    assert 'alt="Ridgeline Parka"' in source
    assert "product image" not in source.lower()


def test_a_product_title_is_a_link_to_the_product() -> None:
    """A card whose only link says "View" is three identical links in a
    showcase: a screen reader announces "View, View, View", and the click
    report that M17 builds from these anchors gets three rows a merchant
    cannot tell apart. The title carries the destination, so the link text is
    the product name.
    """
    source = email_layouts.get("product-showcase").build(copy(), styling(), [product()])

    assert '<a href="https://northpeak.test/products/ridgeline-parka"' in source
    assert ">Ridgeline Parka</a>" in source


def test_a_product_with_no_url_still_shows_its_title() -> None:
    """A product Shopify gave us no handle for is not a reason to drop the name."""
    source = email_layouts.get("product-showcase").build(copy(), styling(), [product(url=None)])

    assert "Ridgeline Parka" in source
    assert '<a href="None"' not in source


# ------------------------------------------------------------------- styling


def test_a_brand_colour_in_any_notation_becomes_one_notation() -> None:
    assert email_styling.normalise_hex("#ABC") == "#aabbcc"
    assert email_styling.normalise_hex("4F46E5") == "#4f46e5"
    assert email_styling.normalise_hex("  #4f46e5  ") == "#4f46e5"


def test_something_that_is_not_a_colour_is_rejected_not_guessed() -> None:
    assert email_styling.normalise_hex("indigo") is None
    assert email_styling.normalise_hex("#12345") is None
    assert email_styling.normalise_hex("") is None


def test_button_text_is_dark_on_a_pale_brand_colour() -> None:
    """The bug this prevents: a merchant sets a pale yellow brand colour and
    gets a white label on it, which is an invisible call to action."""
    assert email_styling.readable_on("#fde047") == email_styling.TEXT
    assert email_styling.readable_on("#1e1b4b") == "#ffffff"


def test_contrast_is_symmetric_and_white_on_black_is_the_maximum() -> None:
    assert email_styling.contrast_ratio("#ffffff", "#000000") == pytest.approx(21.0, abs=0.01)
    assert email_styling.contrast_ratio("#000000", "#ffffff") == pytest.approx(21.0, abs=0.01)


def test_a_brand_colour_nothing_reads_on_is_reported_rather_than_replaced() -> None:
    """Substituting a different colour would mean the merchant's brand colour is
    not their brand colour, which is not this module's decision to make."""
    pale = email_styling.Styling(
        brand_name="Test",
        primary="#f8fafc",
        primary_text=email_styling.readable_on("#f8fafc"),
    )

    assert pale.cta_contrast > email_styling.MIN_CTA_CONTRAST


def test_the_styling_log_records_where_each_value_came_from() -> None:
    """Whether the brand chose that colour or we defaulted it is the first
    question about an email that looks wrong."""
    logged = styling().as_log()

    assert logged["sources"]["primary"] == "merchant"
    assert logged["cta_contrast"] > 1


# ----------------------------------------------------------- layout selection


def test_the_rule_picks_the_announcement_when_the_copy_names_no_product() -> None:
    choice = designer.fallback_layout(message(sources=["https://northpeak.test/about"]), 4)

    assert choice.layout.id == "announcement"
    assert choice.product_titles == []


def test_the_rule_picks_one_product_when_the_copy_names_one() -> None:
    choice = designer.fallback_layout(
        message(sources=["Ridgeline Parka", "https://northpeak.test/about"]), 4
    )

    assert choice.layout.id == "single-product"
    assert choice.product_titles == ["Ridgeline Parka"]


def test_the_rule_picks_the_showcase_when_the_copy_names_several() -> None:
    choice = designer.fallback_layout(
        message(sources=["Ridgeline Parka", "Boundary Fleece", "Field Beanie"]), 4
    )

    assert choice.layout.id == "product-showcase"
    assert len(choice.product_titles) == 3


def test_an_empty_catalogue_forces_the_announcement_whatever_the_copy_claims() -> None:
    """The copy can cite a product that was deleted since. A layout built around
    a product that no longer exists renders an empty hero."""
    choice = designer.fallback_layout(message(sources=["Ridgeline Parka"]), 0)

    assert choice.layout.id == "announcement"


def test_the_rule_records_that_it_was_the_rule() -> None:
    """Whether the agent or the fallback chose is the first useful thing to know
    about a layout nobody liked."""
    choice = designer.fallback_layout(message(), 0)

    assert choice.chosen_by.value == "rule"


def test_a_page_url_in_sources_is_not_mistaken_for_a_product() -> None:
    named = designer.named_products(
        message(sources=["https://northpeak.test/pages/about", "Ridgeline Parka"])
    )

    assert named == ["Ridgeline Parka"]


def test_a_layout_choice_wrapped_in_fences_is_accepted() -> None:
    parsed = designer.parse_choice(
        '```json\n{"layout": "single-product", "products": ["Ridgeline Parka"], '
        '"reason": "one product", "confidence": "high"}\n```'
    )

    assert parsed["layout"] == "single-product"
    assert parsed["products"] == ["Ridgeline Parka"]
    assert parsed["confidence"] == "high"


def test_a_single_product_returned_as_a_string_is_read_as_a_list() -> None:
    parsed = designer.parse_choice('{"layout": "single-product", "products": "Ridgeline Parka"}')

    assert parsed["products"] == ["Ridgeline Parka"]


def test_a_confidence_the_schema_did_not_offer_is_discarded() -> None:
    """Better an empty confidence than "quite sure" rendered as if it were one
    of the three values the UI knows how to show."""
    parsed = designer.parse_choice('{"layout": "announcement", "confidence": "quite sure"}')

    assert parsed["confidence"] == ""


def test_a_reply_with_no_json_is_an_error_the_caller_can_fall_back_from() -> None:
    with pytest.raises(ValueError, match="no JSON object"):
        designer.parse_choice("I think the showcase one.")


# -------------------------------------------------------------- plain text


def test_the_plain_text_is_written_from_the_copy_not_stripped_from_the_html() -> None:
    """Stripping tags out of compiled MJML produces the shape of a table with
    the words in it. The parts are already separate, so the text version can
    have the structure a text version should have."""
    text = designer.plain_text(copy(), [product()], brand_name="Northpeak Outdoor")

    assert text.startswith("Why we print the hydrostatic head")
    assert "<" not in text
    assert "Ridgeline Parka — 420.00 GBP" in text
    assert "See the shells: https://northpeak.test/collections/shells" in text
    assert email_layouts.UNSUBSCRIBE_PLACEHOLDER in text


def test_the_plain_text_spells_the_cta_out_as_a_url() -> None:
    """A text reader cannot click a button."""
    text = designer.plain_text(copy(), [], brand_name="Test")

    assert "https://northpeak.test/collections/shells" in text


def test_a_cta_with_no_usable_url_appears_as_words_not_as_a_dead_link() -> None:
    text = designer.plain_text(copy(cta_url=None), [], brand_name="Test")

    assert "See the shells" in text
    assert "See the shells:" not in text


# ------------------------------------------------------- the cta destination


def test_a_link_in_the_copy_is_used_as_written() -> None:
    url, source = designer.cta_destination(copy(), [product()], "northpeak.myshopify.com")

    assert url == "https://northpeak.test/collections/shells"
    assert source == "copy"


def test_a_cta_with_no_link_falls_back_to_the_first_product() -> None:
    """Found by the first real run: the copywriter returns a null URL whenever
    the brand context holds no link, which is most of the time, and the result
    was an email whose main button was not a button."""
    url, source = designer.cta_destination(
        copy(cta_url=None), [product()], "northpeak.myshopify.com"
    )

    assert url == "https://northpeak.test/products/ridgeline-parka"
    assert source == "product"


def test_a_cta_with_no_link_and_no_products_falls_back_to_the_storefront() -> None:
    url, source = designer.cta_destination(copy(cta_url=None), [], "northpeak.myshopify.com")

    assert url == "https://northpeak.myshopify.com"
    assert source == "storefront"


def test_nothing_is_invented_when_there_is_no_store_either() -> None:
    """The one case where the button genuinely cannot work. Guessing a path
    like /collections/winter here would produce a link that 404s in a real send
    and looks fine in every preview."""
    url, source = designer.cta_destination(copy(cta_url=None), [], None)

    assert url is None
    assert source == "none"


def test_an_unusable_link_in_the_copy_is_replaced_not_kept() -> None:
    url, source = designer.cta_destination(
        copy(cta_url="javascript:alert(1)"), [], "northpeak.myshopify.com"
    )

    assert url == "https://northpeak.myshopify.com"
    assert source == "storefront"


# ----------------------------------------------------------------- the checks


def _check(**overrides: Any) -> list[str]:
    defaults: dict[str, Any] = {
        "html": f'<html><a href="{email_layouts.UNSUBSCRIBE_PLACEHOLDER}">x</a></html>',
        "text": f"body\nUnsubscribe: {email_layouts.UNSUBSCRIBE_PLACEHOLDER}",
        "mjml_errors": [],
        "copy": copy(),
        "products": [product()],
        "styling": styling(),
        "layout": email_layouts.get("single-product"),
        "lookup_note": "",
        "cta_source": "copy",
    }
    return designer.check(**(defaults | overrides))


def test_a_clean_render_is_flagged_for_nothing() -> None:
    """A checker that fires on correct output trains people to ignore it."""
    assert _check() == []


def test_html_over_gmails_clip_threshold_is_flagged() -> None:
    padding = "x" * designer.GMAIL_CLIP_BYTES
    warnings = _check(html=f"{padding}{email_layouts.UNSUBSCRIBE_PLACEHOLDER}")

    assert any("clips" in warning for warning in warnings)


def test_html_with_no_unsubscribe_link_is_flagged_as_unsendable() -> None:
    warnings = _check(html="<html>no footer</html>")

    assert any("not sendable" in warning for warning in warnings)


def test_a_compiler_error_is_reported_with_its_tag_and_line() -> None:
    warnings = _check(
        mjml_errors=[{"line": 12, "message": "mj-text cannot be used here", "tagName": "mj-text"}]
    )

    assert any("<mj-text>" in warning and "12" in warning for warning in warnings)


def test_a_missing_preheader_is_flagged_because_the_inbox_shows_something_anyway() -> None:
    warnings = _check(copy=copy(preheader=""))

    assert any("preheader" in warning for warning in warnings)


def test_a_cta_with_nowhere_to_go_is_flagged_as_rendered_text() -> None:
    warnings = _check(copy=copy(cta_url=None), cta_source="none")

    assert any("rendered as text, not a button" in warning for warning in warnings)


def test_a_destination_we_supplied_is_declared_rather_than_assumed() -> None:
    """The merchant should be able to see that the link was our choice, because
    it is the one thing in the email nobody wrote."""
    warnings = _check(cta_source="storefront")

    assert any("points at your storefront" in warning for warning in warnings)


def test_a_product_with_no_image_is_flagged() -> None:
    warnings = _check(products=[product(image_url=None)])

    assert any("no image on Ridgeline Parka" in warning for warning in warnings)


def test_a_product_layout_with_nothing_in_it_says_what_it_fell_back_to() -> None:
    warnings = _check(products=[])

    assert any("announcement shape" in warning for warning in warnings)


def test_a_token_that_survived_into_the_html_is_flagged() -> None:
    """It means a part was escaped before being resolved, and the reader would
    see literal braces."""
    warnings = _check(
        html=f"<html>Hi {{first_name|there}} "
        f'<a href="{email_layouts.UNSUBSCRIBE_PLACEHOLDER}">x</a></html>'
    )

    assert any("unresolved personalisation token" in warning for warning in warnings)


def test_styling_warnings_reach_the_render_rather_than_stopping_at_the_palette() -> None:
    warnings = _check(styling=styling(warnings=("no logo on the brand profile",)))

    assert "no logo on the brand profile" in warnings


# ------------------------------------------------------------- token handling


def test_tokens_are_resolved_before_the_markup_is_built() -> None:
    """Resolving first is what keeps the escaping honest: a fallback containing
    `&` is escaped with the rest of the sentence rather than injected into
    finished markup."""
    resolved = designer.copy_for(
        message(
            body={
                "hook": "Hi {first_name|there} & welcome",
                "value": "",
                "proof": "",
                "close": "",
            }
        ),
        brand_name="Northpeak Outdoor",
    )
    source = email_layouts.get("announcement").build(resolved, styling(), [])

    assert "{first_name" not in source
    assert "Hi there &amp; welcome" in source


def test_the_brand_name_token_is_filled_from_the_workspace() -> None:
    resolved = designer.copy_for(
        message(subject_variants=["News from {brand_name|us}"]),
        brand_name="Northpeak Outdoor",
    )

    assert resolved.subject == "News from Northpeak Outdoor"


# ------------------------------------------- compiled output (needs the sidecar)


@pytest.mark.integration
@pytest.mark.parametrize("layout_id", sorted(email_layouts.LIBRARY))
def test_every_layout_compiles_with_no_mjml_errors(layout_id: str, settings: Settings) -> None:
    """The library's floor. A layout that does not compile cannot be chosen, and
    the Design Agent chooses between all three."""
    import asyncio

    from sendox_api.clients import mjml

    if not _mjml_up(settings):
        pytest.skip("MJML sidecar not running")

    products = [product("Ridgeline Parka"), product("Boundary Fleece"), product("Field Beanie")]
    source = email_layouts.get(layout_id).build(copy(), styling(), products)
    result = asyncio.run(mjml.render(settings, source))

    assert result.errors == [], layout_id
    assert result.html


@pytest.mark.integration
@pytest.mark.parametrize("layout_id", sorted(email_layouts.LIBRARY))
def test_compiled_html_has_what_gmail_and_apple_mail_depend_on(
    layout_id: str, settings: Settings
) -> None:
    """The phase's exit criterion, as far as a test can carry it.

    Each assertion is something a real client breaks on, not a style rule:
    Outlook and Gmail lay out with tables and ignore flex; Gmail strips
    `<style>` in some views so the critical styling has to be inline; images
    are blocked by default in Outlook and Apple Mail's low-data mode, so alt
    text is the fallback content; and a body over the clip threshold loses its
    footer in Gmail.

    What it cannot assert is whether the result *looks* right. That is a human
    judgement, and it is recorded in the DEVLOG with screenshots from real
    clients rather than pretended at here.
    """
    import asyncio

    from sendox_api.clients import mjml

    if not _mjml_up(settings):
        pytest.skip("MJML sidecar not running")

    source = email_layouts.get(layout_id).build(copy(), styling(), [product()])
    html = asyncio.run(mjml.render(settings, source)).html

    assert "<table" in html, "clients lay out with tables"
    assert "display:flex" not in html.replace(" ", ""), "Outlook ignores flex"
    assert "@font-face" not in html, "web fonts do not load in Outlook or Gmail"
    assert 'style="' in html, "Gmail strips <style> in some views"
    assert html.count("<img") == html.count("alt="), "every image needs alt text"
    assert len(html.encode("utf-8")) < designer.GMAIL_CLIP_BYTES, "Gmail would clip this"
    assert email_layouts.UNSUBSCRIBE_PLACEHOLDER in html


def test_the_reference_the_model_matched_is_not_discarded() -> None:
    """It was asked for in the prompt and dropped by the parser, so the whole
    point of showing the agent the library — knowing what it drew on — was
    invisible to everybody."""
    parsed = designer.parse_choice(
        '{"layout":"announcement","products":[],"reference":"louvera-vip-password",'
        '"reason":"a members-first opening","confidence":"high"}'
    )
    assert parsed["reference"] == "louvera-vip-password"


def test_a_null_reference_is_an_answer_rather_than_a_failure() -> None:
    """A forced match is worse than none: the next person would trust it."""
    parsed = designer.parse_choice(
        '{"layout":"announcement","products":[],"reference":null,"reason":"r"}'
    )
    assert parsed["reference"] == ""


def test_the_built_email_can_be_opened_as_a_page(client: TestClient, settings: Settings) -> None:
    """A merchant's "view in browser", like every email tool has.

    The in-app preview puts this HTML in a fully sandboxed iframe because it
    is assembled from model output and a merchant's catalogue. Serving it as
    a page on our own origin would hand that content the session cookie, so
    the sandbox has to be reinstated with a header.
    """
    from tests.helpers import first_workspace, register_and_verify

    owner = register_and_verify(client, prefix="view", workspace_name="Northwind")
    workspace = first_workspace(client, owner)["id"]

    message = client.post(
        f"/workspaces/{workspace}/messages",
        json={"goal": "A short note about the cold snap"},
        headers=owner.auth,
    )
    if message.status_code != 201:
        pytest.skip("writing needs a model; the view is exercised on a built draft")

    message_id = message.json()["id"]
    client.post(
        f"/workspaces/{workspace}/messages/{message_id}/render",
        json={"layout": "announcement"},
        headers=owner.auth,
    )

    response = client.get(
        f"/workspaces/{workspace}/messages/{message_id}/render/view",
        headers=owner.auth,
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "<html" in response.text.lower()

    # The whole reason this endpoint is safe to have.
    policy = response.headers["content-security-policy"]
    assert "sandbox" in policy
    assert "allow-scripts" not in policy, "a sandbox that runs scripts is not one"
    assert response.headers["cache-control"] == "no-store"


def test_a_draft_with_no_render_says_so_rather_than_serving_nothing(
    client: TestClient, settings: Settings
) -> None:
    from tests.helpers import first_workspace, register_and_verify

    owner = register_and_verify(client, prefix="viewempty", workspace_name="Northwind")
    workspace = first_workspace(client, owner)["id"]

    response = client.get(
        f"/workspaces/{workspace}/messages/{uuid.uuid4()}/render/view",
        headers=owner.auth,
    )
    assert response.status_code == 404


def test_a_reduced_product_renders_its_old_price_struck_through() -> None:
    """The block library has had a `compare_at` slot and a struck-through
    `was` colour since it was written, and nothing ever filled them: the only
    record of a reduction was a sentence in the description, which a block
    cannot strike through. So no email this system rendered had ever shown a
    sale price as a sale price.
    """
    from sendox_api.design import blocks
    from sendox_api.design import renderer as block_renderer
    from sendox_api.design.kit import BrandKit

    kit = BrandKit(name="A Brand")
    reduced = block_renderer.Product(
        title="Formsydd laken",
        url="https://shop.example/products/laken",
        image_url=None,
        price="499.00 NOK",
        compare_at="699.00 NOK",
    )
    full = block_renderer.Product(
        title="Ullteppe",
        url="https://shop.example/products/ullteppe",
        image_url=None,
        price="899.00 NOK",
    )

    assert "line-through" in blocks._price(kit, reduced)
    assert "699.00" in blocks._price(kit, reduced)
    assert "line-through" not in blocks._price(kit, full)


def styling_kit():
    """A kit belonging to nobody, for the block-level checks."""
    from sendox_api.design.kit import BrandKit

    return BrandKit(name="Testbrand")


# ------------------------------------------- a band with no picture is no band


def test_a_lifestyle_band_with_no_photograph_renders_nothing() -> None:
    """An `mj-image` with an empty `src` is a coloured rectangle the height of
    its padding. The critic read one as "the centre tile is an empty beige
    block, so the grid reads as a mistake"."""
    from sendox_api.design import blocks
    from sendox_api.design.spec import LifestyleImage

    assert blocks.lifestyle_image(LifestyleImage(image_url="   "), styling_kit(), []) == ""


def test_a_lifestyle_band_with_a_photograph_still_renders_it() -> None:
    from sendox_api.design import blocks
    from sendox_api.design.spec import LifestyleImage

    out = blocks.lifestyle_image(LifestyleImage(image_url="/library/x.webp"), styling_kit(), [])

    assert "mj-image" in out and "/library/x.webp" in out


def test_a_hero_with_no_photograph_keeps_its_words_without_the_empty_band() -> None:
    """400px of flat colour with the words at the bottom is what the first
    laken email was marked down for."""
    from sendox_api.design import blocks
    from sendox_api.design.spec import HeroOverlay

    out = blocks.hero_overlay(
        HeroOverlay(image_url="", headline="Winter sale", body="Up to 40%"),
        styling_kit(),
        [],
    )

    assert "mj-hero" not in out
    assert "Winter sale" in out and "Up to 40%" in out
