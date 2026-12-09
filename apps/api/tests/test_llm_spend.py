"""What a model call costs, and the ways of not paying for it twice.

No network. The transport is replaced by one that counts how often it was
asked, because "was the API called" is the whole question here.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import httpx2
import pytest

from sendox_api.clients import claude
from sendox_api.config import Settings
from sendox_api.services import generation, prompts


class Transport:
    """Stands where the SDK client does. Remembers every request body."""

    def __init__(self, replies: list[Any] | None = None) -> None:
        self.asked: list[dict[str, Any]] = []
        self.replies = replies or []
        self.messages = self

    @asynccontextmanager
    async def stream(self, **body: Any) -> Any:
        self.asked.append(body)
        reply = self.replies.pop(0) if self.replies else "an answer"
        if isinstance(reply, Exception):
            raise reply
        message = SimpleNamespace(
            model=body["model"],
            content=[SimpleNamespace(type="text", text=reply)],
            usage=SimpleNamespace(
                input_tokens=1000,
                output_tokens=500,
                cache_creation_input_tokens=0,
                cache_read_input_tokens=2000,
            ),
        )

        async def final() -> Any:
            return message

        yield SimpleNamespace(get_final_message=final)


@pytest.fixture
def transport(monkeypatch: pytest.MonkeyPatch) -> Transport:
    fake = Transport()
    monkeypatch.setattr(claude, "_client", lambda *_, **__: fake)
    return fake


def _settings(**changes: Any) -> Settings:
    return Settings(anthropic_api_key="sk-ant-test").model_copy(
        update={"llm_cache": False, "demo_mode": False, "llm_batch": False, **changes}
    )


def _question() -> str:
    # Unique per test run: the table is real, and yesterday's run must not
    # answer today's.
    return f"a question nobody has asked before {uuid.uuid4()}"


# ----------------------------------------------------------- kept replies


async def test_the_same_question_is_answered_once(transport: Transport) -> None:
    settings, prompt = _settings(llm_cache=True), _question()
    try:
        first = await claude.complete(settings, prompt, system="rules")
        second = await claude.complete(settings, prompt, system="rules")

        assert len(transport.asked) == 1
        assert second.text == first.text
        assert second.replayed and not first.replayed
        assert second.dollars == 0
    finally:
        claude.forget(
            settings, claude.reply_key(settings.anthropic_model, "rules", prompt, 16000, [])
        )


async def test_a_normal_build_never_uses_a_kept_reply(transport: Transport) -> None:
    """Production, where both switches are off: every build asks the model."""
    kept, prompt = _settings(llm_cache=True), _question()
    try:
        await claude.complete(kept, prompt)
        await claude.complete(_settings(), prompt)
        await claude.complete(_settings(), prompt)

        assert len(transport.asked) == 3
    finally:
        claude.forget(kept, claude.reply_key(kept.anthropic_model, None, prompt, 16000, []))


async def test_a_rebuild_asks_again_and_keeps_the_new_answer(transport: Transport) -> None:
    settings, prompt = _settings(demo_mode=True), _question()
    transport.replies = ["the first", "the second"]
    try:
        await claude.complete(settings, prompt)
        with claude.fresh():
            again = await claude.complete(settings, prompt)
        after = await claude.complete(settings, prompt)

        assert again.text == "the second"
        assert len(transport.asked) == 2
        assert after.text == "the second" and after.replayed
    finally:
        claude.forget(settings, claude.reply_key(settings.anthropic_model, None, prompt, 16000, []))


def test_the_key_is_everything_that_decides_the_answer() -> None:
    picture = claude.Image(data=b"one", media_type="image/png")
    base = claude.reply_key("m", "s", "p", 100, [picture])

    assert base == claude.reply_key("m", "s", "p", 100, [picture])
    assert base != claude.reply_key("other", "s", "p", 100, [picture])
    assert base != claude.reply_key("m", "other", "p", 100, [picture])
    assert base != claude.reply_key("m", "s", "other", 100, [picture])
    assert base != claude.reply_key("m", "s", "p", 100, [])
    assert base != claude.reply_key(
        "m", "s", "p", 100, [claude.Image(data=b"two", media_type="image/png")]
    )


# ------------------------------------------------------- the prompt cache


async def test_what_stays_the_same_is_marked_and_pictures_come_late(
    transport: Transport,
) -> None:
    prompt = claude.CACHE_MARK.join(["the blocks", "the brand", "the references", "the brief"])
    picture = claude.Image(data=b"\x89PNG not really", media_type="image/png")

    await claude.complete(_settings(), prompt, system="rules", images=[picture])

    content = transport.asked[0]["messages"][0]["content"]
    assert [part["type"] for part in content] == ["text", "text", "image", "text", "text"]
    # Three stable parts are cacheable, the brief is not.
    assert ["cache_control" in part for part in content] == [True, True, False, True, False]
    assert content[-1]["text"] == "the brief"
    assert claude.CACHE_MARK.strip() not in "".join(part.get("text", "") for part in content)


async def test_a_prompt_with_no_marks_is_sent_as_it_always_was(transport: Transport) -> None:
    picture = claude.Image(data=b"\x89PNG not really", media_type="image/png")

    await claude.complete(_settings(), "look at this", images=[picture])

    content = transport.asked[0]["messages"][0]["content"]
    assert [part["type"] for part in content] == ["image", "text"]


def test_the_design_prompt_puts_what_never_changes_first() -> None:
    """The block vocabulary is the same for every brand, so it leads; a brief
    above it would make the whole prefix new on every call."""
    _, body = prompts.get("email.design").render(
        brand_context="BRAND",
        retrieved_context="",
        product_context="CATALOGUE",
        audience_context="",
        brief="BRIEF",
        tokens="",
        schema="SCHEMA",
        blocks="BLOCKS",
        library="REFERENCES",
        retry="",
    )
    parts = body.split(claude.CACHE_MARK)

    assert len(parts) == 4
    assert "BLOCKS" in parts[0] and "BRAND" in parts[1]
    assert "REFERENCES" in parts[2]
    assert "BRIEF" in parts[3] and "BRIEF" not in "".join(parts[:3])


# ------------------------------------------------------------------ retries


async def test_a_read_timeout_is_tried_once_more(transport: Transport) -> None:
    transport.replies = [httpx2.ReadTimeout("nothing arrived"), "second time lucky"]

    completion = await claude.complete(_settings(), _question())

    assert completion.text == "second time lucky"
    assert len(transport.asked) == 2


async def test_two_timeouts_are_a_failure_not_a_third_try(transport: Transport) -> None:
    transport.replies = [httpx2.ReadTimeout("no"), httpx2.ReadTimeout("no"), "never read"]

    with pytest.raises(claude.ClaudeCallFailed):
        await claude.complete(_settings(), _question())
    assert len(transport.asked) == 2


async def test_an_unreadable_reply_is_asked_for_once_more(monkeypatch: pytest.MonkeyPatch) -> None:
    replies = ['{"a": 1} and then some {nonsense', '{"a": 2}']
    row = SimpleNamespace()

    async def once(*_: Any, **__: Any) -> tuple[Any, str]:
        return row, replies.pop(0)

    monkeypatch.setattr(generation, "_run_once", once)

    def strict(text: str) -> None:
        import json

        json.loads(text)

    _, text = await generation.run(
        _settings(),
        None,  # type: ignore[arg-type]
        uuid.uuid4(),
        agent="design",
        assembled=None,  # type: ignore[arg-type]
        readable=strict,
    )

    assert text == '{"a": 2}'
    assert replies == []


# -------------------------------------------------------------------- money


def test_a_call_is_priced_by_what_each_kind_of_token_costs() -> None:
    plain = claude.price("claude-opus-5-5", input_tokens=1_000_000, output_tokens=0)
    assert plain == pytest.approx(4.0)
    assert claude.price(
        "claude-opus-5-5", input_tokens=0, output_tokens=1_000_000
    ) == pytest.approx(20.0)
    # A cache read is a tenth of input; a batch is half of everything.
    assert claude.price(
        "claude-opus-5-5", input_tokens=0, output_tokens=0, cache_read=1_000_000
    ) == pytest.approx(0.4)
    assert claude.price(
        "claude-opus-5-5", input_tokens=1_000_000, output_tokens=0, batch=True
    ) == pytest.approx(2.0)
    # The longer name wins: 5.5 is not priced as 5.
    assert claude.price("claude-opus-5", input_tokens=1_000_000, output_tokens=0) == 5.0
    assert claude.price("something-unknown", input_tokens=10, output_tokens=10) == 0.0


async def test_an_email_adds_up_what_its_calls_cost(transport: Transport) -> None:
    settings = _settings()
    with claude.ledger() as book:
        await claude.complete(settings, _question())
        await claude.complete(settings, _question())

    assert len(book.calls) == 2
    assert book.dollars == pytest.approx(
        2
        * claude.price(
            settings.anthropic_model,
            input_tokens=1000,
            output_tokens=500,
            cache_read=2000,
        )
    )
    assert book.cache_read_tokens == 4000
