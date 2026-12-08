"""Claude client configuration handling.

No network: a missing key must produce a clear message rather than a stack trace
from inside a request handler, and that is testable without calling the API.
"""

import pytest

from sendox_api.clients import claude
from sendox_api.config import Settings


def test_not_configured_without_a_key() -> None:
    assert not claude.is_configured(Settings(anthropic_api_key=None))
    assert not claude.is_configured(Settings(anthropic_api_key=""))


def test_configured_with_a_key() -> None:
    assert claude.is_configured(Settings(anthropic_api_key="sk-ant-test"))


async def test_completing_without_a_key_raises_a_clear_error() -> None:
    with pytest.raises(claude.ClaudeNotConfigured) as caught:
        await claude.complete(Settings(anthropic_api_key=None), "hello")

    assert "ANTHROPIC_API_KEY" in str(caught.value)


def test_model_default_is_current() -> None:
    """The scope document names a model id that does not exist; this is the real one."""
    assert Settings(_env_file=None).anthropic_model == "claude-sonnet-5"


# ------------------------------- an email is taller than the API will accept


def _picture(width: int, height: int) -> bytes:
    import io

    from PIL import Image as Pillow

    out = io.BytesIO()
    Pillow.new("RGB", (width, height), (200, 180, 160)).save(out, format="PNG")
    return out.getvalue()


def _size_of(data: bytes) -> tuple[int, int]:
    import io

    from PIL import Image as Pillow

    return Pillow.open(io.BytesIO(data)).size


def test_a_very_tall_email_is_scaled_to_fit() -> None:
    """`image_dimensions_too_large` is a 400 with no partial answer, and it
    cost two files of the first production import batch."""
    fitted = claude.fit(claude.Image(data=_picture(600, 12000), media_type="image/png"))

    width, height = _size_of(fitted.data)
    assert height == claude.MAX_IMAGE_EDGE
    # Scaled, not cropped: a crop changes what the model is asked about.
    assert width == 400
    assert fitted.media_type == "image/jpeg"


def test_a_very_wide_image_is_scaled_the_same_way() -> None:
    fitted = claude.fit(claude.Image(data=_picture(9000, 600), media_type="image/png"))

    assert _size_of(fitted.data)[0] == claude.MAX_IMAGE_EDGE


def test_an_image_within_the_limit_is_left_exactly_alone() -> None:
    """Re-encoding every screenshot to prove it is small enough would lose
    detail on the ones that never had a problem."""
    original = _picture(600, 4000)

    fitted = claude.fit(claude.Image(data=original, media_type="image/png"))

    assert fitted.data == original
    assert fitted.media_type == "image/png"


def test_something_that_is_not_an_image_is_passed_through() -> None:
    item = claude.Image(data=b"not a picture", media_type="image/png")

    assert claude.fit(item) is item


def _heavy(width: int, height: int) -> bytes:
    """A PNG that cannot be compressed: random pixels, so the bytes are real."""
    import io
    import os

    from PIL import Image as Pillow

    out = io.BytesIO()
    Pillow.frombytes("RGB", (width, height), os.urandom(width * height * 3)).save(out, format="PNG")
    return out.getvalue()


def test_an_image_over_the_weight_limit_is_re_encoded() -> None:
    """Five megabytes per image, counted after base64 — so the ceiling on the
    bytes we hold is nearer four. A full-page PNG screenshot passes it easily."""
    data = _heavy(2200, 2200)
    assert len(data) > claude.MAX_IMAGE_BYTES

    fitted = claude.fit(claude.Image(data=data, media_type="image/png"))

    assert len(fitted.data) <= claude.MAX_IMAGE_BYTES
    assert fitted.media_type == "image/jpeg"
    # Quality first, pixels second: a screenshot survives JPEG at 85 better
    # than it survives being halved.
    assert _size_of(fitted.data) == (2200, 2200)


def test_an_image_both_too_tall_and_too_heavy_is_fixed_on_both_counts() -> None:
    data = _heavy(1400, 9000)

    fitted = claude.fit(claude.Image(data=data, media_type="image/png"))

    _, height = _size_of(fitted.data)
    assert height <= claude.MAX_IMAGE_EDGE
    assert len(fitted.data) <= claude.MAX_IMAGE_BYTES
