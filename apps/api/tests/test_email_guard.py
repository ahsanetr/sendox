"""Mail to test data is never sent, and the suite never reaches a broker."""

from __future__ import annotations

import pytest

from sendox_api import email, tasks
from sendox_api.config import Settings


def dev(**over: object) -> Settings:
    return Settings(env="development", **over)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "to",
    ["someone@example.com", "Some One <x@example.org>", "a@shop.test", "b@nothing.invalid"],
)
def test_a_reserved_test_address_is_refused_everywhere(to: str) -> None:
    assert email.refusal(dev(), to)


def test_a_process_configured_for_tests_sends_nothing() -> None:
    assert email.refusal(Settings(env="test"), "person@gmail.com")


def test_development_may_use_a_local_mail_catcher_and_nothing_else(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The developer's own .env may hold real mail-service keys, which is the
    # next test's case, not this one's.
    monkeypatch.setattr(email.ses, "is_configured", lambda _: False)
    assert email.refusal(dev(smtp_host="mailpit"), "person@gmail.com") is None
    assert email.refusal(dev(smtp_host="localhost"), "person@gmail.com") is None
    assert email.refusal(dev(smtp_host="smtp.sendgrid.net"), "person@gmail.com")


def test_the_task_refuses_without_touching_a_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    def explode(*_: object, **__: object) -> None:
        raise AssertionError("a refused message reached the transport")

    monkeypatch.setattr(email, "send", explode)
    monkeypatch.setattr(tasks, "get_settings", lambda: dev())
    answer = tasks.send_email.run("someone@example.com", "s", "t")
    assert answer["status"] == "refused"


def test_queueing_from_a_test_reaches_no_broker(queued_tasks: list[object]) -> None:
    tasks.queue_email(email.Outgoing(to="someone@example.com", subject="s", text="t"))
    tasks.heartbeat.delay()
    assert [one.name for one in queued_tasks] == ["sendox.send_email", "sendox.heartbeat"]  # type: ignore[attr-defined]


def test_real_mail_service_keys_outside_production_send_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(email.ses, "is_configured", lambda _: True)
    assert email.refusal(dev(smtp_host="localhost"), "person@gmail.com")
    # Production settings refuse to load with development secrets, so the
    # production case is the same settings with the name changed.
    live = dev().model_copy(update={"env": "production"})
    assert email.refusal(live, "person@gmail.com") is None
