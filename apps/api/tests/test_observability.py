"""What Sentry is told, and when it is told nothing at all.

These assert the configuration rather than mocking `sentry_sdk.init` and
checking it was called: the point of the module is the *values* it passes, and
a test that only proves a function ran would pass with every one of them wrong.
So `init` runs for real against a syntactically valid DSN pointing nowhere, and
the resulting client options are read back.
"""

from __future__ import annotations

import logging

import pytest

from sendox_api import observability
from sendox_api.config import Settings

# Well-formed and unroutable: `init` parses it and builds a client, and the
# transport never reaches anything because nothing is ever flushed.
FAKE_DSN = "https://a0b1c2d3e4f5@o0.ingest.sentry.io/0"

# `env="production"` makes `Settings` refuse the development defaults, which is
# exactly what it is for — so a production Settings in a test has to carry
# throwaway values that are merely not the defaults.
NOT_THE_DEFAULTS = {
    "jwt_secret": "test-only-jwt-secret-long-enough-for-hs256-abcdefghijkl",
    "encryption_key": "test-only-encryption-key-not-the-shipped-default-mnopqr",
}


@pytest.fixture(autouse=True)
def _isolate() -> object:
    """Each test gets a process that has not started Sentry yet."""
    import sentry_sdk

    observability._reset_for_tests()
    yield
    # Leave no client installed for the rest of the suite.
    sentry_sdk.init(dsn=None)
    observability._reset_for_tests()


def _options(service: str, **overrides: object) -> dict:
    import sentry_sdk

    fields = {"env": "production", "sentry_dsn": FAKE_DSN, **NOT_THE_DEFAULTS, **overrides}
    settings = Settings(**fields)  # type: ignore[arg-type]
    assert observability.start(settings, service=service) is True
    client = sentry_sdk.get_client()
    return dict(client.options)


def test_no_dsn_means_sentry_is_never_started() -> None:
    """The laptop case. It must not require an account, and must stay quiet."""
    settings = Settings(env="development", sentry_dsn=None)
    assert observability.start(settings, service="api") is False


def test_empty_string_dsn_is_also_off() -> None:
    """An unset Railway variable arrives as "" rather than as None."""
    settings = Settings(env="production", sentry_dsn="", **NOT_THE_DEFAULTS)  # type: ignore[arg-type]
    assert observability.start(settings, service="api") is False


def test_traces_are_sampled_at_ten_percent() -> None:
    assert _options("api")["traces_sample_rate"] == pytest.approx(0.1)


def test_profiling_is_off() -> None:
    assert _options("api")["profiles_sample_rate"] == pytest.approx(0.0)


def test_no_pii_is_sent() -> None:
    """Merchant contact lists live in this database."""
    assert _options("api")["send_default_pii"] is False


def test_metrics_are_dropped_before_sending() -> None:
    """`enable_metrics` is a no-op since 2.68, so the hook is the enforcement."""
    before = _options("api")["before_send_metric"]
    assert before is not None
    assert before(object(), object()) is None


def test_release_is_the_deployed_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAILWAY_GIT_COMMIT_SHA", "abc123def456")
    assert _options("api")["release"] == "abc123def456"


def test_environment_is_the_railway_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAILWAY_ENVIRONMENT_NAME", "production")
    assert _options("api")["environment"] == "production"


def test_environment_falls_back_to_our_own_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    """Off Railway nothing sets it, and "unknown" would be useless."""
    monkeypatch.delenv("RAILWAY_ENVIRONMENT_NAME", raising=False)
    assert _options("api", env="staging")["environment"] == "staging"


def test_logging_integration_sends_errors_and_breadcrumbs_warnings() -> None:
    """Warnings give context; only errors raise an event."""
    assert observability.BREADCRUMB_LEVEL == logging.WARNING
    assert observability.EVENT_LEVEL == logging.ERROR

    integrations = _options("api")["integrations"]
    logging_integration = next(i for i in integrations if type(i).__name__ == "LoggingIntegration")
    # `_handler` is the one that raises events; `_breadcrumb_handler` is the
    # one that only records context. The names read the other way round.
    assert logging_integration._breadcrumb_handler.level == logging.WARNING
    assert logging_integration._handler.level == logging.ERROR


def test_the_api_gets_the_fastapi_integration() -> None:
    names = {type(i).__name__ for i in _options("api")["integrations"]}
    assert "FastApiIntegration" in names
    assert "StarletteIntegration" in names
    assert "CeleryIntegration" not in names


@pytest.mark.parametrize("service", ["worker", "beat"])
def test_celery_processes_get_the_celery_integration(service: str) -> None:
    names = {type(i).__name__ for i in _options(service)["integrations"]}
    assert "CeleryIntegration" in names
    assert "FastApiIntegration" not in names


def test_starting_twice_does_not_build_a_second_client() -> None:
    """Celery can emit more than one startup signal in one process."""
    import sentry_sdk

    settings = Settings(env="production", sentry_dsn=FAKE_DSN, **NOT_THE_DEFAULTS)  # type: ignore[arg-type]
    assert observability.start(settings, service="worker") is True
    first = sentry_sdk.get_client()

    assert observability.start(settings, service="worker") is True
    assert sentry_sdk.get_client() is first


def test_both_celery_signals_are_connected() -> None:
    """Beat never emits `celeryd_init`, so wiring only that would miss it."""
    from celery.signals import beat_init, celeryd_init

    from sendox_api import worker

    worker_receivers = [ref() for _, ref in celeryd_init.receivers]
    assert worker._start_sentry_for_worker in worker_receivers
    beat_receivers = [ref() for _, ref in beat_init.receivers]
    assert worker._start_sentry_for_beat in beat_receivers
