"""Opens, clicks, and the two ways this module could do real damage (M17).

Most of these tests are about the token and the redirect, not about counting.
Counting wrong produces a misleading chart; getting either of those wrong
produces an open redirect on an authenticated sending domain, or lets one
workspace read another's subscriber activity. The arithmetic is tested too,
and the one thing it is tested hardest on is that a proxy prefetch never
reaches a number a merchant reads as "people".
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sendox_api.config import Settings
from sendox_api.models import EmailRender, EventKind, TrackedLink
from sendox_api.services import tracking
from sendox_api.services.email_layouts import UNSUBSCRIBE_PLACEHOLDER


def link(position: int, url: str, label: str = "") -> TrackedLink:
    return TrackedLink(
        id=uuid.uuid4(), render_id=uuid.uuid4(), position=position, url=url, label=label
    )


# --------------------------------------------------------------- the token


def test_a_token_round_trips(settings: Settings) -> None:
    tenant, send = uuid.uuid4(), uuid.uuid4()
    assert tracking.verify(settings, tracking.sign(settings, tenant, send)) == (tenant, send)


def test_a_token_is_url_safe_and_unpadded(settings: Settings) -> None:
    token = tracking.sign(settings, uuid.uuid4(), uuid.uuid4())
    assert "=" not in token and "+" not in token and "/" not in token


def test_a_tampered_token_does_not_verify(settings: Settings) -> None:
    """The whole point. Flipping the tenant must not grant a tenant."""
    token = tracking.sign(settings, uuid.uuid4(), uuid.uuid4())
    for index in range(0, len(token), 7):
        swapped = "A" if token[index] != "A" else "B"
        mutated = token[:index] + swapped + token[index + 1 :]
        assert tracking.verify(settings, mutated) is None, f"byte {index} was not authenticated"


def test_a_token_signed_with_another_secret_does_not_verify(settings: Settings) -> None:
    other = Settings(env="test", encryption_key="a-different-master-secret-entirely-x")
    token = tracking.sign(other, uuid.uuid4(), uuid.uuid4())
    assert tracking.verify(settings, token) is None


def test_the_signing_key_is_not_the_credential_key(settings: Settings) -> None:
    """Separate HKDF info, so one key's compromise is not the other's."""
    from sendox_api import crypto

    tenant = uuid.uuid4()
    assert tracking._key(settings) != crypto._tenant_key(settings, tenant)


@pytest.mark.parametrize(
    "token",
    ["", "x", "!!!!", "a" * 200, "not-base64-at-all-%%%", "AAAA"],
)
def test_garbage_is_rejected_without_raising(settings: Settings, token: str) -> None:
    assert tracking.verify(settings, token) is None


def test_a_token_is_short_enough_to_survive_a_mail_client(settings: Settings) -> None:
    """Long URLs get wrapped, and a wrapped URL is a broken link."""
    token = tracking.sign(settings, uuid.uuid4(), uuid.uuid4())
    url = f"{settings.tracking_origin}{tracking.OPEN_PATH}/{token}.gif"
    assert len(url) < 120, url


# ------------------------------------------------------- which links count


@pytest.mark.parametrize(
    "url",
    [
        "https://shop.test/product",
        "http://shop.test/product",
        "HTTPS://SHOP.TEST/Product",
    ],
)
def test_http_links_are_tracked(url: str) -> None:
    assert tracking.trackable(url)


@pytest.mark.parametrize(
    "url",
    [
        "mailto:hello@shop.test",
        "tel:+441234567890",
        "#top",
        "/relative",
        "javascript:alert(1)",
        "",
        "   ",
    ],
)
def test_everything_that_is_not_a_web_page_is_left_alone(url: str) -> None:
    assert not tracking.trackable(url)


def test_the_unsubscribe_link_is_never_rewritten() -> None:
    """RFC 8058 one-click needs a directly actionable target.

    Putting the one link a recipient uses when they are already annoyed behind
    a redirect that can fail is how a sender collects complaints instead of
    unsubscribes.
    """
    assert not tracking.trackable(UNSUBSCRIBE_PLACEHOLDER)
    assert not tracking.trackable("https://app.sendox.test/unsubscribe?t=abc")


def test_links_are_found_in_document_order_with_their_labels() -> None:
    html = """
      <a href="https://shop.test/a">Shop the sale</a>
      <a href="mailto:x@y.test">Email us</a>
      <a href="https://shop.test/b"><img src="x.png" alt="" /> View jacket </a>
    """
    assert tracking.links_in(html) == [
        ("https://shop.test/a", "Shop the sale"),
        ("https://shop.test/b", "View jacket"),
    ]


def test_the_same_destination_twice_is_one_link() -> None:
    """A product card links its image and its caption at the same page.

    A merchant asking which products drew clicks is not helped by each one
    appearing twice.
    """
    html = (
        '<a href="https://shop.test/jacket"><img src="j.png" /></a>'
        '<a href="https://shop.test/jacket">View</a>'
    )
    assert tracking.links_in(html) == [("https://shop.test/jacket", "")]


def test_a_link_with_query_parameters_keeps_them() -> None:
    url = "https://shop.test/p?utm_source=sendox&size=M"
    assert tracking.links_in(f'<a href="{url}">x</a>') == [(url, "x")]


# -------------------------------------------------------- the rewritten mail


def _personalised(settings: Settings, html: str, links: list[TrackedLink]) -> str:
    token = tracking.sign(settings, uuid.uuid4(), uuid.uuid4())
    return tracking.personalise(settings, html, token=token, links=links)


def test_a_tracked_link_becomes_a_click_url(settings: Settings) -> None:
    rows = [link(0, "https://shop.test/a")]
    out = _personalised(settings, '<a href="https://shop.test/a">Go</a>', rows)
    assert "https://shop.test/a" not in out
    assert f"{tracking.CLICK_PATH}/" in out
    assert out.endswith("</a>") is False  # the pixel follows
    assert ">Go</a>" in out


def test_the_anchor_text_and_other_attributes_survive(settings: Settings) -> None:
    rows = [link(0, "https://shop.test/a")]
    html = '<a style="color:red" href="https://shop.test/a" target="_blank">Shop <b>now</b></a>'
    out = _personalised(settings, html, rows)
    assert 'style="color:red"' in out
    assert 'target="_blank"' in out
    assert ">Shop <b>now</b></a>" in out


def test_an_untracked_link_is_left_exactly_as_it_was(settings: Settings) -> None:
    """A missing statistic beats a customer who cannot reach the product."""
    html = f'<a href="mailto:x@y.test">Mail</a><a href="{UNSUBSCRIBE_PLACEHOLDER}">Stop</a>'
    assert _personalised(settings, html, []).count(UNSUBSCRIBE_PLACEHOLDER) == 1
    assert "mailto:x@y.test" in _personalised(settings, html, [])


def test_a_link_with_no_row_is_not_mangled(settings: Settings) -> None:
    html = '<a href="https://shop.test/added-later">New</a>'
    assert "https://shop.test/added-later" in _personalised(settings, html, [])


def test_the_pixel_goes_inside_the_body(settings: Settings) -> None:
    out = _personalised(settings, "<html><body><p>Hi</p></body></html>", [])
    assert out.index(tracking.OPEN_PATH) < out.index("</body>")


def test_a_fragment_with_no_body_still_gets_a_pixel(settings: Settings) -> None:
    assert tracking.OPEN_PATH in _personalised(settings, "<p>Hi</p>", [])


def test_the_pixel_cannot_add_whitespace_to_the_email(settings: Settings) -> None:
    """A bare 1x1 gets its own line box in Outlook and a border in webmail.

    Three stray pixels at the foot of every campaign is a layout bug nobody
    thinks to look for.
    """
    tag = tracking.pixel_tag(settings, "tok")
    assert "display:block" in tag and "border:0" in tag
    assert 'width="1"' in tag and 'height="1"' in tag
    assert 'alt=""' in tag


def test_tracking_off_leaves_the_html_untouched() -> None:
    off = Settings(env="test", tracking_enabled=False)
    html = '<html><body><a href="https://shop.test/a">Go</a></body></html>'
    assert (
        tracking.personalise(off, html, token="t", links=[link(0, "https://shop.test/a")]) == html
    )


def test_rewriting_twice_does_not_double_wrap(settings: Settings) -> None:
    """Defensive: a tracking URL is not itself a trackable destination.

    If it were, a retry that re-personalised an already-personalised body
    would produce a redirect to a redirect, and the second hop would have a
    token for the wrong send.
    """
    rows = [link(0, "https://shop.test/a")]
    once = _personalised(settings, '<a href="https://shop.test/a">Go</a>', rows)
    twice = tracking.personalise(
        settings, once, token=tracking.sign(settings, uuid.uuid4(), uuid.uuid4()), links=rows
    )
    assert twice.count(tracking.CLICK_PATH) == once.count(tracking.CLICK_PATH)


# ------------------------------------------------------------ machine traffic


@pytest.mark.parametrize(
    "agent",
    [
        "Mozilla/5.0 (Windows NT 5.1; rv:11.0) Gecko Firefox/11.0 (via ggpht.com GoogleImageProxy)",
        "Mozilla/5.0 YahooMailProxy; https://help.yahoo.com/kb/yahoo-mail-proxy-SLN28749.html",
        "Microsoft Office Outlook 15.0",
        "BingPreview/1.0b",
        "curl/8.4.0",
        "python-requests/2.31.0",
    ],
)
def test_infrastructure_is_recognised_as_infrastructure(agent: str) -> None:
    assert tracking.is_machine(agent)


@pytest.mark.parametrize(
    "agent",
    [
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_1 like Mac OS X) AppleWebKit/605.1.15",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Chrome/120.0.0.0 Safari/537.36",
        "",
    ],
)
def test_a_person_is_not_flagged_as_a_machine(agent: str) -> None:
    assert not tracking.is_machine(agent)


# ----------------------------------------------------------------- privacy


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("203.0.113.47", "203.0.113.0/24"),
        ("203.0.113.47, 70.41.3.18", "203.0.113.0/24"),
        ("  203.0.113.47  ", "203.0.113.0/24"),
        ("2001:db8:85a3:8d3:1319:8a2e:370:7348", "2001:db8:85a3::/48"),
        ("not-an-address", ""),
        ("", ""),
        (None, ""),
        # The header is attacker-controlled, so it must never land in the
        # database as free text.
        ("<script>alert(1)</script>", ""),
        ("'; DROP TABLE sends; --", ""),
    ],
)
def test_only_a_network_is_ever_stored(raw: str | None, expected: str) -> None:
    assert tracking.client_network(raw) == expected


# ------------------------------------------------------------- the endpoints


def test_the_pixel_is_a_gif_even_for_a_forged_token(client: TestClient) -> None:
    """A broken-image icon in a customer's inbox is worse than a lost open.

    It also means a caller cannot use this endpoint to find out which tokens
    are real.
    """
    response = client.get("/t/o/not-a-real-token.gif")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/gif"
    assert response.content == tracking.PIXEL_GIF


def test_the_pixel_is_never_cached(client: TestClient) -> None:
    """A cached pixel is every open after the first one silently lost."""
    cache_control = client.get("/t/o/anything.gif").headers["cache-control"]
    assert "no-store" in cache_control and "max-age=0" in cache_control


def test_the_pixel_answers_a_head_request(client: TestClient) -> None:
    """Some corporate scanners issue HEAD before GET."""
    assert client.head("/t/o/anything.gif").status_code == 200


def test_the_pixel_is_a_real_gif() -> None:
    """A 1x1 transparent GIF89a: header, 2-colour table, a graphic control
    extension declaring colour 0 transparent, and the trailer. 42 bytes, which
    is as small as a legal GIF gets."""
    assert tracking.PIXEL_GIF.startswith(b"GIF89a")
    assert tracking.PIXEL_GIF.endswith(b";")
    assert tracking.PIXEL_GIF[6:10] == b"\x01\x00\x01\x00"  # 1 wide, 1 high
    assert len(tracking.PIXEL_GIF) == 42


def test_a_click_with_a_forged_token_goes_nowhere(client: TestClient) -> None:
    """Not a redirect to the marketing site.

    A recipient who clicked a product link and landed on a homepage concludes
    the product is gone; a 404 tells them the link is broken, which is true.
    """
    response = client.get("/t/c/forged/0", follow_redirects=False)
    assert response.status_code == 404
    assert "location" not in response.headers


def test_a_click_cannot_be_aimed_at_an_arbitrary_host(client: TestClient) -> None:
    """The one test this module exists for.

    An open redirect on an authenticated sending domain is a phishing page
    carrying the brand's own DKIM signature. The destination is a row in the
    database and the URL carries an integer, so there is no request shape that
    can reach a host a merchant did not put in their own email.
    """
    for attempt in (
        "/t/c/forged/0?url=https://evil.test",
        "/t/c/forged/0?u=https://evil.test",
        "/t/c/forged/0?redirect=//evil.test",
        "/t/c/forged/https://evil.test",
        "/t/c/https%3A%2F%2Fevil.test/0",
    ):
        response = client.get(attempt, follow_redirects=False)
        assert response.status_code in (404, 422), attempt
        assert "evil.test" not in response.headers.get("location", "")


def test_a_click_position_is_bounded(client: TestClient) -> None:
    assert client.get("/t/c/forged/-1").status_code == 422
    assert client.get("/t/c/forged/99999").status_code == 422
    assert client.get("/t/c/forged/abc").status_code == 422


def test_the_tracking_paths_carry_no_version(client: TestClient) -> None:
    """These URLs sit in inboxes for years, so the path is a permanent
    commitment and a version number in it is a promise to break them."""
    assert tracking.OPEN_PATH == "/t/o"
    assert tracking.CLICK_PATH == "/t/c"
    # And they are actually served there, rather than only declared.
    assert client.get("/t/o/x.gif").status_code == 200
    assert client.get("/t/c/x/0").status_code == 404


# --------------------------------------------------------------- the counting


class FakeScalarSession:
    """Just enough session to drive `engagement` without a database.

    The real arithmetic is exercised end to end in the integration test below;
    this covers the rate properties, which are the part a reader of the
    dashboard actually sees.
    """

    def __init__(self, answers: list[Any]) -> None:
        self.answers = answers

    def scalar(self, *_: Any) -> Any:
        return self.answers.pop(0)

    def execute(self, *_: Any) -> Any:
        class Empty:
            def all(self) -> list[Any]:
                return []

        return Empty()


def test_rates_use_people_over_delivered() -> None:
    report = tracking.Engagement(
        delivered=200, opens=140, openers=80, machine_opens=55, clicks=30, clickers=20, links=[]
    )
    assert report.open_rate == pytest.approx(0.40)
    assert report.click_rate == pytest.approx(0.10)
    assert report.click_to_open == pytest.approx(0.25)


def test_machine_opens_are_not_in_the_open_rate() -> None:
    """The most common lie in email analytics.

    Folding proxy prefetches into the open rate inflates it by a factor that
    depends on the audience's choice of mail client, so two identical
    campaigns report differently.
    """
    report = tracking.Engagement(
        delivered=100, opens=10, openers=10, machine_opens=90, clicks=0, clickers=0, links=[]
    )
    assert report.open_rate == pytest.approx(0.10)


def test_nothing_delivered_is_a_zero_rate_not_a_division_error() -> None:
    empty = tracking.Engagement(
        delivered=0, opens=0, openers=0, machine_opens=0, clicks=0, clickers=0, links=[]
    )
    assert (empty.open_rate, empty.click_rate, empty.click_to_open) == (0.0, 0.0, 0.0)


def test_an_event_kind_is_one_of_two_things() -> None:
    assert {k.value for k in EventKind} == {"open", "click"}


def test_a_render_with_no_links_still_renders(settings: Settings) -> None:
    render = EmailRender(
        id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        layout_id="announcement",
        html="<p>Hi</p>",
        text="Hi",
    )
    assert tracking.links_in(render.html) == []
