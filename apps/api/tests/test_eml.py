"""What has to be true of an imported email before it is stored or fetched.

These are the tests the importer was asked for by name, and the reason is
narrow: the files being uploaded are emails sent to a real person, and the
cost of getting this wrong is not a bad reference. It is registering an open
on their address, or keeping their address in the library.
"""

from __future__ import annotations

from email.message import EmailMessage

import pytest

from sendox_api.services import eml


def an_email(html: str, *, subject: str = "Our winter sale is here") -> bytes:
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = "news@brand.example"
    message["To"] = "operator@personal.example"
    message.set_content("the plain part")
    message.add_alternative(html, subtype="html")
    return message.as_bytes()


def test_the_open_tracking_pixel_never_survives_to_be_fetched() -> None:
    """The one that matters: importing must not report an open.

    dengage's `/op/` path is how the operator's own newsletters arrive, and it
    serves a plausibly-sized image rather than a 1x1, so the size check alone
    would have let it through.
    """
    cleaned = eml.clean(
        an_email(
            '<body><img src="https://t.dengage.com/op/abc123?e=operator@personal.example"'
            ' width="20" height="20">'
            '<img src="https://cdn.brand.example/hero.jpg" width="600">'
            "</body>"
        )
    )

    assert cleaned.pixels_removed == 1
    assert "dengage" not in cleaned.html
    # And the survivor is the only thing offered for fetching.
    assert cleaned.remote_images == ("https://cdn.brand.example/hero.jpg",)


@pytest.mark.parametrize(
    "tag",
    [
        '<img src="https://x.example/p.gif" width="1" height="1">',
        '<img src="https://x.example/p.gif" width="1">',
        '<img src="https://x.example/p.gif" style="width:1px;height:1px">',
        '<img src="https://x.example/p.gif" style="display:none">',
        '<img src="https://x.example/p.gif" style="opacity:0">',
        '<img src="https://x.example/track/open.php?id=7">',
        '<img src="https://x.example/wf/open?upn=9">',
        '<img src="https://x.example/__ptq.gif">',
    ],
)
def test_every_shape_of_pixel_is_removed(tag: str) -> None:
    cleaned = eml.clean(an_email(f"<body>{tag}</body>"))

    assert cleaned.pixels_removed == 1
    assert cleaned.remote_images == ()


def test_a_real_photograph_is_not_mistaken_for_a_pixel() -> None:
    cleaned = eml.clean(
        an_email(
            '<body><img src="https://cdn.brand.example/bed.jpg" width="600" height="400"></body>'
        )
    )

    assert cleaned.pixels_removed == 0
    assert cleaned.remote_images == ("https://cdn.brand.example/bed.jpg",)


def test_links_are_defused_and_their_targets_kept_as_inert_text() -> None:
    """No href, so nothing can be followed from the rendered page — and the
    target survives for a person to read."""
    cleaned = eml.clean(
        an_email(
            '<body><a href="https://click.brand.example/r/xyz?e=operator@personal.example">'
            "Shop the sale</a></body>"
        )
    )

    assert cleaned.links_defused == 1
    assert "href=" not in cleaned.html.replace("data-sendox-href=", "")
    assert "data-sendox-href" in cleaned.html
    assert "Shop the sale" in cleaned.html


def test_the_recipient_address_is_gone_from_the_body_and_from_the_urls() -> None:
    cleaned = eml.clean(
        an_email(
            "<body><p>Sent to operator@personal.example.</p>"
            '<a href="https://brand.example/unsub?email=operator@personal.example">'
            "Unsubscribe</a>"
            "<p>Questions? support@brand.example</p></body>",
            subject="A note for operator@personal.example",
        )
    )

    assert "operator@personal.example" not in cleaned.html
    assert "operator@personal.example" not in cleaned.subject
    # Brand addresses go too: a design reference loses nothing by not knowing
    # who support@ is.
    assert "support@brand.example" not in cleaned.html
    assert cleaned.addresses_removed >= 3


def test_scripts_and_handlers_never_reach_the_browser() -> None:
    """The cleaned HTML is rendered in a real browser to photograph it."""
    cleaned = eml.clean(
        an_email(
            "<body><script>fetch('https://x.example/stolen')</script>"
            '<iframe src="https://x.example"></iframe>'
            '<img src="https://cdn.brand.example/a.jpg" width="600" onerror="alert(1)">'
            "</body>"
        )
    )

    assert "<script" not in cleaned.html and "<iframe" not in cleaned.html
    assert "onerror" not in cleaned.html
    assert cleaned.remote_images == ("https://cdn.brand.example/a.jpg",)


def test_an_image_the_file_carried_needs_no_request_at_all() -> None:
    message = EmailMessage()
    message["Subject"] = "With an attachment"
    message.set_content("plain")
    message.add_alternative('<body><img src="cid:hero-1" width="600"></body>', subtype="html")
    message.get_payload()[-1].add_related(
        b"\x89PNG not really", maintype="image", subtype="png", cid="<hero-1>"
    )

    cleaned = eml.clean(message.as_bytes())

    assert cleaned.remote_images == ()
    assert [item.cid for item in cleaned.inline_images] == ["hero-1"]
    assert cleaned.inline_images[0].media_type == "image/png"


def test_a_data_uri_image_is_dropped_rather_than_rendered() -> None:
    cleaned = eml.clean(an_email('<body><img src="data:image/png;base64,AAAA" width="600"></body>'))

    assert cleaned.remote_images == ()
    assert "data:image" not in cleaned.html


def test_a_file_with_no_html_part_says_so() -> None:
    message = EmailMessage()
    message["Subject"] = "Text only"
    message.set_content("no design in here")

    with pytest.raises(eml.CannotRead):
        eml.clean(message.as_bytes())


def test_the_subject_survives_for_pairing_a_screenshot_with_its_file() -> None:
    cleaned = eml.clean(an_email("<body><p>hello</p></body>", subject="24 hours only"))

    assert cleaned.subject == "24 hours only"
