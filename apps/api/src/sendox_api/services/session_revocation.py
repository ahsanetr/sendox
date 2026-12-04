"""Making "sign out" mean the token stops working.

A session is a signed token that the API can check without looking anything
up, which is the point of it — and the reason signing out did nothing on the
server. Logout cleared the browser's cookie; the token itself went on being
accepted for the rest of its seven days. Anybody holding a copy — from a
shared computer's history, a proxy log, the sign-in response that carries it
in its body — was still signed in after the person had signed out.

So a signed-out token is written down, and every request checks the list.

**In Redis, with an expiry equal to the token's own.** The list only has to
remember a token until it would have expired anyway, after which the
signature check refuses it unaided — so the list cleans itself up and never
grows past the number of people who signed out this week.

**By the token's hash, not the token.** The list is then useless to anyone
who reads it: it names sessions that are over, and cannot be turned back into
one that is not.

**If Redis cannot be reached, requests are let through.** The alternative is
that a Redis blip signs everybody out and nobody can sign back in until it
recovers. A revoked token working for the length of an outage is the smaller
harm, and it is logged, so it is a known window rather than a silent one.
"""

import hashlib
from datetime import UTC, datetime
from functools import lru_cache

import redis
import structlog

from sendox_api.config import Settings

log = structlog.get_logger(__name__)

PREFIX = "sendox:signed-out:"
# A check that hangs is worse than a check that fails: it is on every request.
TIMEOUT_SECONDS = 1.0


@lru_cache(maxsize=4)
def _client(redis_url: str) -> redis.Redis:
    return redis.Redis.from_url(
        redis_url, socket_timeout=TIMEOUT_SECONDS, socket_connect_timeout=TIMEOUT_SECONDS
    )


def _key(token: str) -> str:
    return PREFIX + hashlib.sha256(token.encode("utf-8")).hexdigest()


def revoke(settings: Settings, token: str, expires_at: datetime) -> bool:
    """Stop accepting this token. Returns whether it was written down.

    An already-expired token needs no entry: the signature check refuses it.
    """
    remaining = int((expires_at - datetime.now(UTC)).total_seconds())
    if remaining <= 0:
        return True
    try:
        _client(settings.redis_url).set(_key(token), b"1", ex=remaining)
    except redis.RedisError as exc:
        log.warning("session.revoke_failed", error=str(exc)[:200])
        return False
    return True


def is_revoked(settings: Settings, token: str) -> bool:
    """Whether this token was signed out. False if that cannot be determined."""
    try:
        return bool(_client(settings.redis_url).exists(_key(token)))
    except redis.RedisError as exc:
        log.warning("session.revocation_check_failed", error=str(exc)[:200])
        return False
