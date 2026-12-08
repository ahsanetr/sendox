"""Anthropic Claude client.

Thin on purpose: the agents (Strategy, Copywriting, Optimization) each own their
prompts, and this module owns only the transport, the model choice and the "is it
configured?" question — so a missing API key is a clear message rather than a
stack trace from inside a request handler.
"""

import io
from base64 import b64encode
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import structlog
from anthropic import AnthropicError, AsyncAnthropic
from anthropic.types import ImageBlockParam, TextBlockParam

from sendox_api.config import Settings

REQUEST_TIMEOUT_SECONDS = 60.0

# A call that has to look at half a dozen email designs and then write a
# structured plan is a different kind of request, and sixty seconds is not
# enough for it — the composer's largest briefs timed out every time, which
# reads as the model being unavailable rather than as the clock being wrong.
VISION_TIMEOUT_SECONDS = 300.0

# Roughly how long a thousand output tokens takes, with room to spare. The
# timeout is derived from `max_tokens` rather than fixed, because the whole
# point of asking for sixteen thousand tokens is that the answer is long.
SECONDS_PER_THOUSAND_TOKENS = 20.0

# Thinking tokens count against max_tokens, so a tight ceiling truncates the
# answer rather than merely shortening it.
DEFAULT_MAX_TOKENS = 16000


class ClaudeNotConfigured(RuntimeError):
    """No API key is set, so no generation can be attempted."""


class ClaudeCallFailed(RuntimeError):
    """The API rejected or failed the request."""


@dataclass(frozen=True, slots=True)
class Completion:
    text: str
    model: str
    input_tokens: int
    output_tokens: int
    # Cache accounting, separate because the two are billed differently:
    # writing a cache entry costs more than plain input, reading one costs
    # about a tenth. Summed into one number, neither is visible.
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0


def is_configured(settings: Settings) -> bool:
    return bool(settings.anthropic_api_key)


def _client(settings: Settings, timeout: float = REQUEST_TIMEOUT_SECONDS) -> AsyncAnthropic:
    if not settings.anthropic_api_key:
        raise ClaudeNotConfigured(
            "ANTHROPIC_API_KEY is not set. Add it to .env to enable AI generation."
        )
    return AsyncAnthropic(api_key=settings.anthropic_api_key, timeout=timeout)


log = structlog.get_logger(__name__)

# The longest edge the API will accept on an image. Anything past it is
# refused outright: `image_dimensions_too_large`, a 400, no partial answer.
MAX_IMAGE_EDGE = 8000

# And the weight. The limit is five megabytes per image, counted after base64,
# which inflates by about a third — so the real ceiling on the bytes we hold is
# nearer four. A full-page screenshot of a long email is a PNG of exactly this
# size: lossless, mostly flat colour, and several megabytes of it.
MAX_IMAGE_BYTES = 4 * 1024 * 1024

# What to try, in order, when something is too heavy. JPEG first at a quality
# nobody would notice on a screenshot, then progressively smaller, because
# halving the pixels costs more than halving the quality.
QUALITY_STEPS = (85, 70, 55)
SCALE_STEPS = (1.0, 0.75, 0.5)


@dataclass(frozen=True, slots=True)
class Image:
    """An image to look at, alongside the prompt."""

    data: bytes
    media_type: str


def fit(item: Image) -> Image:
    """The same picture, inside the API's dimension limit.

    An email photographed at full length is tall — a long sale email runs past
    8000px easily, and the first production import batch lost two files to
    exactly that, with a 400 and nothing to show the operator but a stack
    trace. The visual QA loop photographs its own renders the same way, so the
    same wall was waiting there.

    Scaled rather than cropped. A crop would change what the model is being
    asked about; a scale keeps the whole design and loses only detail that an
    8000px-tall JPEG of an email never really had.
    """
    try:
        from PIL import Image as Pillow

        opened = Pillow.open(io.BytesIO(item.data))
        was = opened.size
        too_wide = max(was) > MAX_IMAGE_EDGE
        too_heavy = len(item.data) > MAX_IMAGE_BYTES
        if not too_wide and not too_heavy:
            return item

        picture: Any = opened
        if too_wide:
            ratio = MAX_IMAGE_EDGE / max(was)
            picture = picture.resize(
                (max(1, int(picture.width * ratio)), max(1, int(picture.height * ratio))),
                # `Image.Resampling.LANCZOS` rather than the deprecated alias
                # on the module, which mypy does not see and Pillow will
                # remove.
                Pillow.Resampling.LANCZOS,
            )

        flat = picture.convert("RGB")
        best: bytes | None = None
        for scale in SCALE_STEPS:
            candidate = flat
            if scale < 1.0:
                candidate = flat.resize(
                    (max(1, int(flat.width * scale)), max(1, int(flat.height * scale))),
                    Pillow.Resampling.LANCZOS,
                )
            for quality in QUALITY_STEPS:
                out = io.BytesIO()
                candidate.save(out, format="JPEG", quality=quality, optimize=True)
                best = out.getvalue()
                if len(best) <= MAX_IMAGE_BYTES:
                    log.info(
                        "claude.image_fitted",
                        was=f"{len(item.data)}B {was}",
                        now=f"{len(best)}B {candidate.size}",
                        quality=quality,
                    )
                    return Image(data=best, media_type="image/jpeg")
    except Exception:  # noqa: BLE001 — an unreadable image is the caller's problem
        return item
    # Everything was tried and it is still heavy. Sending the smallest version
    # and letting the API judge beats refusing to look at the email at all.
    if best is not None:
        log.warning("claude.image_still_heavy", bytes=len(best))
        return Image(data=best, media_type="image/jpeg")
    return item


async def complete(
    settings: Settings,
    prompt: str,
    *,
    system: str | None = None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    image: Image | None = None,
    images: Sequence[Image] | None = None,
    model: str | None = None,
    cache_system: bool = True,
) -> Completion:
    """One-shot completion. Agents build the prompt; this just sends it.

    `max_tokens` is deliberately generous. Thinking tokens count against it, so a
    small ceiling can be consumed entirely by reasoning and return empty text —
    the failure looks like the model ignoring you.

    The system prompt is marked cacheable. It is the static half of every
    call — the designer's rules, the hard constraints, the voice — and it is
    identical across every request a workspace makes, while the body carries
    the brief and the catalogue that differ each time. A cached prefix is
    billed at a tenth of the input rate on a hit, and the design prompt's
    system block is most of a thousand tokens before the body starts.

    Marking it is free when it does not help: a prefix below the model's
    minimum cacheable length is ignored rather than rejected. Measured on
    the design prompt, whose system block is 671 tokens: the first call
    wrote 671 cache tokens and the second read 671, so it is well above
    whatever that minimum currently is.
    """
    looking = [*([image] if image is not None else []), *(images or [])]
    # Scaled to the work asked for, not a flat ceiling. A structured plan of
    # four thousand tokens takes minutes to write, and sixty seconds killed
    # one — the SDK then retried it twice, so the caller waited 239 seconds
    # to be told the request timed out.
    budget = max(REQUEST_TIMEOUT_SECONDS, max_tokens / 1000 * SECONDS_PER_THOUSAND_TOKENS)
    client = _client(settings, VISION_TIMEOUT_SECONDS if looking else budget)

    # Images, when there are any, go before the text. The model reads in
    # order, and a question asked before the thing it is about produces an
    # answer about the question.
    #
    # `images` rather than `image` because the composer shows the model
    # several reference designs at once: learning visual taste means seeing
    # more than one, and seeing them side by side is the difference between
    # being inspired and being copied.
    content: list[TextBlockParam | ImageBlockParam] = []
    for raw in looking:
        # Every call site, rather than each of them remembering: the composer,
        # the design critic, the pairwise comparison and the library importer
        # all hand over photographs of whole emails.
        item = fit(raw)
        content.append(
            ImageBlockParam(
                type="image",
                source={
                    "type": "base64",
                    "media_type": item.media_type,  # type: ignore[typeddict-item]
                    "data": b64encode(item.data).decode(),
                },
            )
        )
    content.append(TextBlockParam(type="text", text=prompt))

    # The system prompt as a cacheable block rather than a bare string.
    # Anthropic caches a *prefix*, so the marker has to sit on the part that
    # does not change — which is why the brief and the catalogue stay in the
    # body where they belong.
    system_blocks: list[TextBlockParam] = []
    if system:
        block = TextBlockParam(type="text", text=system)
        if cache_system:
            block["cache_control"] = {"type": "ephemeral"}
        system_blocks.append(block)

    try:
        # Streamed, not awaited whole. The composer asks for sixteen thousand
        # tokens while looking at six screenshots, and a non-streaming request
        # of that shape is the one that stalls: on 8 December a design call sat
        # on an ESTABLISHED socket for seventy-five minutes with no bytes, no
        # error and no timeout firing, because the per-request clock cannot
        # tell a slow answer from a dead connection. A stream is read as it
        # arrives, so a connection that stops delivering raises instead of
        # waiting, and the SDK's own helper reassembles the message.
        async with client.messages.stream(
            model=model or settings.anthropic_model,
            max_tokens=max_tokens,
            system=system_blocks,
            messages=[{"role": "user", "content": content}],
        ) as stream:
            message = await stream.get_final_message()
    except AnthropicError as exc:
        raise ClaudeCallFailed(str(exc)) from exc

    text = "".join(block.text for block in message.content if block.type == "text")
    usage = message.usage
    return Completion(
        text=text,
        model=message.model,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        # Reported separately because they are billed separately: writing the
        # cache costs more than normal input, reading it costs a tenth. A
        # single number hides which of those happened.
        cache_write_tokens=getattr(usage, "cache_creation_input_tokens", None) or 0,
        cache_read_tokens=getattr(usage, "cache_read_input_tokens", None) or 0,
    )
