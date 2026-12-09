"""Anthropic Claude client.

Thin on purpose: the agents (Strategy, Copywriting, Optimization) each own their
prompts, and this module owns only the transport, the model choice and the "is it
configured?" question — so a missing API key is a clear message rather than a
stack trace from inside a request handler.
"""

import asyncio
import hashlib
import io
import json
from base64 import b64encode
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

import httpx
import httpx2
import structlog
from anthropic import AnthropicError, APITimeoutError, AsyncAnthropic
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
    # Answered from our own table rather than by the API: nothing was spent.
    replayed: bool = False
    dollars: float = 0.0


def is_configured(settings: Settings) -> bool:
    return bool(settings.anthropic_api_key)


def _client(settings: Settings, timeout: float = REQUEST_TIMEOUT_SECONDS) -> AsyncAnthropic:
    if not settings.anthropic_api_key:
        raise ClaudeNotConfigured(
            "ANTHROPIC_API_KEY is not set. Add it to .env to enable AI generation."
        )
    return AsyncAnthropic(api_key=settings.anthropic_api_key, timeout=timeout)


log = structlog.get_logger(__name__)

# ------------------------------------------------------------------- spending

# A line in a prompt body that says: everything above here is the same next
# time. The API caches a *prefix*, so a template puts what does not change
# first — the block vocabulary, the brand — and this after it, and the brief
# that differs every time goes below. Never reaches the model: the body is
# split here into separately cacheable blocks.
CACHE_MARK = "\n<<<same-next-time>>>\n"

# The API takes four cache breakpoints. One is the system prompt's.
MAX_BODY_MARKS = 3

# Dollars per million tokens, input and output. Matched on the start of the
# model's name, longest first, so a dated snapshot prices as its family.
PRICES: dict[str, tuple[float, float]] = {
    "claude-opus-5-5": (4.0, 20.0),
    "claude-opus-5": (5.0, 25.0),
    "claude-opus-4": (5.0, 25.0),
    "claude-sonnet-5": (2.0, 10.0),
    "claude-sonnet-4": (3.0, 15.0),
    "claude-haiku-5-5": (0.1, 0.5),
    "claude-haiku-4-5": (1.0, 5.0),
}
# Writing a cache entry costs a quarter more than plain input; reading one
# costs a tenth. A batch is half of everything.
CACHE_WRITE, CACHE_READ, BATCH = 1.25, 0.1, 0.5


def price(
    model: str,
    *,
    input_tokens: int,
    output_tokens: int,
    cache_write: int = 0,
    cache_read: int = 0,
    batch: bool = False,
) -> float:
    """What one call cost, in dollars. An unknown model costs nothing here
    rather than a guess: a wrong figure in a report is worse than a gap."""
    for name in sorted(PRICES, key=len, reverse=True):
        if model.startswith(name):
            per_in, per_out = PRICES[name]
            break
    else:
        return 0.0
    spent = (
        input_tokens * per_in
        + cache_write * per_in * CACHE_WRITE
        + cache_read * per_in * CACHE_READ
        + output_tokens * per_out
    ) / 1_000_000
    return spent * (BATCH if batch else 1.0)


@dataclass
class Ledger:
    """Every call made while it was open: what an email cost to build."""

    calls: list[Completion] = field(default_factory=list)

    @property
    def dollars(self) -> float:
        return sum(call.dollars for call in self.calls)

    @property
    def replayed(self) -> int:
        return sum(1 for call in self.calls if call.replayed)

    @property
    def cache_read_tokens(self) -> int:
        return sum(call.cache_read_tokens for call in self.calls)


_ledger: ContextVar[Ledger | None] = ContextVar("sendox_llm_ledger", default=None)
_fresh: ContextVar[bool] = ContextVar("sendox_llm_fresh", default=False)


@contextmanager
def ledger() -> Iterator[Ledger]:
    """Count what is spent inside this block."""
    book = Ledger()
    token = _ledger.set(book)
    try:
        yield book
    finally:
        _ledger.reset(token)


@contextmanager
def fresh() -> Iterator[None]:
    """Ask the model even where a kept reply exists, and keep the new one.

    A merchant who presses rebuild is asking for a different email. Handing
    back the one they just rejected, instantly and for free, would be the
    cache answering a question nobody asked.
    """
    token = _fresh.set(True)
    try:
        yield
    finally:
        _fresh.reset(token)


def keeps_replies(settings: Settings) -> bool:
    return bool(settings.llm_cache or settings.demo_mode)


def reply_key(
    model: str, system: str | None, prompt: str, max_tokens: int, pictures: "Sequence[Image]"
) -> str:
    """The hash of everything that decides the answer."""
    asked = json.dumps(
        [
            model,
            system or "",
            prompt,
            max_tokens,
            [hashlib.sha256(item.data).hexdigest() for item in pictures],
        ],
        ensure_ascii=False,
    )
    return hashlib.sha256(asked.encode()).hexdigest()


def _kept(settings: Settings, key: str) -> Completion | None:
    from sendox_api.db import global_session
    from sendox_api.models import LlmReply

    try:
        with global_session(settings) as session:
            row = session.get(LlmReply, key)
            if row is None:
                return None
            return Completion(
                text=row.reply,
                model=row.model,
                input_tokens=row.input_tokens,
                output_tokens=row.output_tokens,
                replayed=True,
            )
    except Exception as exc:  # noqa: BLE001 — a cache that is down is a miss
        log.warning("claude.reply_cache_unreadable", error=str(exc)[:160])
        return None


def _keep(settings: Settings, key: str, completion: Completion) -> None:
    from sendox_api.db import global_session
    from sendox_api.models import LlmReply

    try:
        with global_session(settings) as session:
            session.merge(
                LlmReply(
                    key=key,
                    model=completion.model,
                    reply=completion.text,
                    input_tokens=completion.input_tokens,
                    output_tokens=completion.output_tokens,
                )
            )
    except Exception as exc:  # noqa: BLE001 — failing to keep it loses nothing
        log.warning("claude.reply_cache_unwritable", error=str(exc)[:160])


def forget(settings: Settings, key: str) -> None:
    """Drop a kept reply: it turned out to be one nobody could read."""
    from sendox_api.db import global_session
    from sendox_api.models import LlmReply

    try:
        with global_session(settings) as session:
            row = session.get(LlmReply, key)
            if row is not None:
                session.delete(row)
    except Exception as exc:  # noqa: BLE001
        log.warning("claude.reply_cache_unwritable", error=str(exc)[:160])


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
    asked_of = model or settings.anthropic_model
    book = _ledger.get()

    # Asked before, in these exact words? Then the answer is already here.
    # Only where replies are kept at all — a merchant's build in production
    # is never one of those places — and never for a rebuild.
    key = ""
    if keeps_replies(settings):
        key = reply_key(asked_of, system, prompt, max_tokens, looking)
        if not _fresh.get():
            kept = _kept(settings, key)
            if kept is not None:
                log.info("claude.replayed", model=asked_of, key=key[:12])
                if book is not None:
                    book.calls.append(kept)
                return kept

    # Scaled to the work asked for, not a flat ceiling. A structured plan of
    # four thousand tokens takes minutes to write, and sixty seconds killed
    # one — the SDK then retried it twice, so the caller waited 239 seconds
    # to be told the request timed out.
    budget = max(REQUEST_TIMEOUT_SECONDS, max_tokens / 1000 * SECONDS_PER_THOUSAND_TOKENS)
    client = _client(settings, VISION_TIMEOUT_SECONDS if looking else budget)

    pictures: list[ImageBlockParam] = []
    for raw in looking:
        # Every call site, rather than each of them remembering: the composer,
        # the design critic, the pairwise comparison and the library importer
        # all hand over photographs of whole emails.
        item = fit(raw)
        pictures.append(
            ImageBlockParam(
                type="image",
                source={
                    "type": "base64",
                    "media_type": item.media_type,  # type: ignore[typeddict-item]
                    "data": b64encode(item.data).decode(),
                },
            )
        )

    # The body, cut where the template said "the same next time". Each part
    # above a cut is a cacheable prefix; the last part is the request itself.
    #
    # Images go before the text that asks about them — the model reads in
    # order, and a question asked before the thing it is about produces an
    # answer about the question — but as late as that allows: before the
    # last stable part, not the first. The reference designs differ per
    # email while the block vocabulary and the brand do not, and a prefix
    # with this email's pictures at the front of it is a prefix no other
    # email can ever reuse.
    parts = [part for part in prompt.split(CACHE_MARK) if part.strip()] or [prompt]
    stable, request = parts[:-1], parts[-1]
    if len(stable) > MAX_BODY_MARKS:
        # Too many cuts for the API: the earliest ones are folded together,
        # which keeps the longest prefix cacheable.
        extra = len(stable) - MAX_BODY_MARKS + 1
        stable = ["\n".join(stable[:extra]), *stable[extra:]]
    content: list[TextBlockParam | ImageBlockParam] = []
    for index, part in enumerate(stable):
        if index == len(stable) - 1 and len(stable) > 1:
            content.extend(pictures)
        block = TextBlockParam(type="text", text=part)
        block["cache_control"] = {"type": "ephemeral"}
        content.append(block)
    if len(stable) < 2:
        content.extend(pictures)
    content.append(TextBlockParam(type="text", text=request))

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

    request_body: dict[str, Any] = {
        "model": asked_of,
        "max_tokens": max_tokens,
        "system": system_blocks,
        "messages": [{"role": "user", "content": content}],
    }
    message: Any = None
    # Once more on a timeout, and only once. A stream that stops delivering
    # is usually a connection that died rather than a model that cannot
    # answer, and the second attempt is a new connection; a third would be
    # paying to find out the same thing again.
    for attempt in (1, 2):
        try:
            if settings.llm_batch:
                message = await _in_a_batch(client, request_body)
            else:
                # Streamed, not awaited whole. The composer asks for sixteen
                # thousand tokens while looking at six screenshots, and a
                # non-streaming request of that shape is the one that stalls:
                # on 8 December a design call sat on an ESTABLISHED socket for
                # seventy-five minutes with no bytes, no error and no timeout
                # firing, because the per-request clock cannot tell a slow
                # answer from a dead connection. A stream is read as it
                # arrives, so a connection that stops delivering raises
                # instead of waiting, and the SDK's own helper reassembles
                # the message.
                async with client.messages.stream(**request_body) as stream:
                    message = await stream.get_final_message()
            break
        except (APITimeoutError, httpx2.TimeoutException, httpx.TimeoutException) as exc:
            # `httpx` as well as the SDK's own: a read that times out in the
            # middle of a stream surfaces as the transport's exception, not
            # the SDK's, and escaped this function as a bare ReadTimeout.
            if attempt == 2:
                raise ClaudeCallFailed(f"timed out twice: {exc}") from exc
            log.warning("claude.timed_out_retrying", model=asked_of)
        except AnthropicError as exc:
            raise ClaudeCallFailed(str(exc)) from exc

    text = "".join(block.text for block in message.content if block.type == "text")
    usage = message.usage
    # Reported separately because they are billed separately: writing the
    # cache costs more than normal input, reading it costs a tenth. A
    # single number hides which of those happened.
    cache_write = getattr(usage, "cache_creation_input_tokens", None) or 0
    cache_read = getattr(usage, "cache_read_input_tokens", None) or 0
    completion = Completion(
        text=text,
        model=message.model,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cache_write_tokens=cache_write,
        cache_read_tokens=cache_read,
        dollars=price(
            message.model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_write=cache_write,
            cache_read=cache_read,
            batch=settings.llm_batch,
        ),
    )
    if key:
        _keep(settings, key, completion)
    if book is not None:
        book.calls.append(completion)
    return completion


BATCH_POLL_SECONDS = 15.0
# Most batches finish inside an hour. Two is where an evaluation should stop
# waiting and say so, rather than sit until the API's own day-long limit.
BATCH_PATIENCE_SECONDS = 2 * 60 * 60.0


async def _in_a_batch(client: AsyncAnthropic, request_body: dict[str, Any]) -> Any:
    """One request, sent as a batch of one and waited for.

    A batch of one is still half price. The evaluation builds its emails side
    by side, so what would be a long queue of waits is many short ones at
    once.
    """
    batch = await client.messages.batches.create(
        requests=[{"custom_id": "only", "params": request_body}]  # type: ignore[typeddict-item]
    )
    waited = 0.0
    while batch.processing_status != "ended":
        if waited >= BATCH_PATIENCE_SECONDS:
            await client.messages.batches.cancel(batch.id)
            raise ClaudeCallFailed("the batch was not answered within two hours")
        await asyncio.sleep(BATCH_POLL_SECONDS)
        waited += BATCH_POLL_SECONDS
        batch = await client.messages.batches.retrieve(batch.id)
    async for entry in await client.messages.batches.results(batch.id):
        if entry.result.type == "succeeded":
            return entry.result.message
        raise ClaudeCallFailed(f"the batch request {entry.result.type}: {entry.result}"[:400])
    raise ClaudeCallFailed("the batch ended with no result")
