"""A token bucket shared by every worker (scope M16 FE-5).

SES publishes a rate in messages per second, and exceeding it earns a
`TooManyRequestsException` and, repeated, a reputation problem. The limit is
per *account*, so it cannot be enforced inside one worker: four Celery
processes each politely sending one a second send four a second.

So the bucket lives in Redis and the refill arithmetic runs inside a Lua
script, which Redis executes atomically. Doing it in Python — read the count,
decide, write it back — is a read-modify-write race, and the window is
exactly where two workers both see the last token.

**Time comes from Redis, not from the caller.** `TIME` inside the script is
the server's clock, so workers whose clocks disagree still share one bucket.
Passing `time.time()` from each worker would let a machine running two
seconds fast mint itself free capacity.

**A refused call returns how long to wait.** Returning `False` makes every
caller invent its own sleep, and they all invent the same one, so they all
wake together and collide again. The bucket already knows when the next token
appears, so it says.
"""

from __future__ import annotations

from dataclasses import dataclass

import structlog

log = structlog.get_logger(__name__)

# Refills at `rate` per second up to `burst`, then hands out one token.
# Returns {allowed, wait_ms}. Keys: the bucket. Args: rate, burst, now is
# taken from the server.
_TOKEN_BUCKET = """
local key = KEYS[1]
local rate = tonumber(ARGV[1])
local burst = tonumber(ARGV[2])
local ttl = tonumber(ARGV[3])

local now = redis.call('TIME')
local now_ms = (tonumber(now[1]) * 1000) + math.floor(tonumber(now[2]) / 1000)

local state = redis.call('HMGET', key, 'tokens', 'at')
local tokens = tonumber(state[1])
local at = tonumber(state[2])

if tokens == nil or at == nil then
  tokens = burst
  at = now_ms
end

-- Refill for the time that has passed, capped at the burst size.
local elapsed_ms = math.max(0, now_ms - at)
tokens = math.min(burst, tokens + (elapsed_ms * rate / 1000.0))

local allowed = 0
local wait_ms = 0
if tokens >= 1.0 then
  tokens = tokens - 1.0
  allowed = 1
else
  -- How long until one whole token exists.
  wait_ms = math.ceil(((1.0 - tokens) / rate) * 1000)
end

redis.call('HMSET', key, 'tokens', tokens, 'at', now_ms)
redis.call('EXPIRE', key, ttl)
return {allowed, wait_ms}
"""


@dataclass(frozen=True, slots=True)
class Decision:
    allowed: bool
    wait_ms: int

    @property
    def wait_seconds(self) -> float:
        return self.wait_ms / 1000.0


def bucket_key(tenant_id: str) -> str:
    """Per tenant, not per account.

    The SES limit is account-wide, but the fairness problem is between
    tenants: one brand sending to fifty thousand people must not starve
    another brand's six-recipient test. A per-tenant bucket whose rates sum
    to under the account limit is the simple version of that, and when the
    sum would exceed it the account-level cap in `sender` is what holds.
    """
    return f"sendox:ratelimit:ses:{tenant_id}"


def acquire(redis_client: object, key: str, *, rate: float, burst: int, ttl: int = 300) -> Decision:
    """Take one token, or say how long until one exists.

    A Redis that is down returns `allowed` — deliberately. The alternative is
    that a Redis outage silently halts every send, and the failure mode of
    sending slightly too fast (SES throttles us, the caller retries) is much
    milder than the failure mode of a campaign that never goes out and never
    says why. The breach is logged.
    """
    if rate <= 0:
        return Decision(False, 1000)
    try:
        raw = redis_client.eval(  # type: ignore[attr-defined]
            _TOKEN_BUCKET, 1, key, str(rate), str(max(1, burst)), str(ttl)
        )
    except Exception as exc:  # noqa: BLE001 - see the docstring
        log.warning("rate_limit.unavailable", key=key, error=str(exc))
        return Decision(True, 0)
    allowed, wait_ms = int(raw[0]), int(raw[1])
    return Decision(bool(allowed), wait_ms)
