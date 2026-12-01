"""Anthropic Claude client.

Thin on purpose: the agents (Strategy, Copywriting, Optimization) each own their
prompts, and this module owns only the transport, the model choice and the "is it
configured?" question — so a missing API key is a clear message rather than a
stack trace from inside a request handler.
"""

from base64 import b64encode
from collections.abc import Sequence
from dataclasses import dataclass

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


def is_configured(settings: Settings) -> bool:
    return bool(settings.anthropic_api_key)


def _client(settings: Settings, timeout: float = REQUEST_TIMEOUT_SECONDS) -> AsyncAnthropic:
    if not settings.anthropic_api_key:
        raise ClaudeNotConfigured(
            "ANTHROPIC_API_KEY is not set. Add it to .env to enable AI generation."
        )
    return AsyncAnthropic(api_key=settings.anthropic_api_key, timeout=timeout)


@dataclass(frozen=True, slots=True)
class Image:
    """An image to look at, alongside the prompt."""

    data: bytes
    media_type: str


async def complete(
    settings: Settings,
    prompt: str,
    *,
    system: str | None = None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    image: Image | None = None,
    images: Sequence[Image] | None = None,
    model: str | None = None,
) -> Completion:
    """One-shot completion. Agents build the prompt; this just sends it.

    `max_tokens` is deliberately generous. Thinking tokens count against it, so a
    small ceiling can be consumed entirely by reasoning and return empty text —
    the failure looks like the model ignoring you.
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
    for item in looking:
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

    try:
        message = await client.messages.create(
            model=model or settings.anthropic_model,
            max_tokens=max_tokens,
            system=system or "",
            messages=[{"role": "user", "content": content}],
        )
    except AnthropicError as exc:
        raise ClaudeCallFailed(str(exc)) from exc

    text = "".join(block.text for block in message.content if block.type == "text")
    return Completion(
        text=text,
        model=message.model,
        input_tokens=message.usage.input_tokens,
        output_tokens=message.usage.output_tokens,
    )
