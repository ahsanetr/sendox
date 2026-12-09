"""Who Google says somebody is, checked with Google.

The browser hands us an ID token after the person picks their Google account.
A token is only a claim until it is verified, and three things about it must
hold: Google signed it, it was issued for *this* application, and the address
in it has been confirmed by Google. The first is the expensive one to do by
hand — fetching and rotating signing keys — so it is asked of Google's own
`tokeninfo` endpoint, which checks the signature and the expiry for us. The
other two are checked here, because `tokeninfo` will happily validate a token
that was issued to somebody else's application.
"""

from dataclasses import dataclass

import httpx

from sendox_api.config import Settings

TOKENINFO_URL = "https://oauth2.googleapis.com/tokeninfo"
ISSUERS = ("accounts.google.com", "https://accounts.google.com")
TIMEOUT = httpx.Timeout(10.0, connect=5.0)


class GoogleSignInUnavailable(Exception):
    """No client id is configured, or Google could not be reached."""


class GoogleTokenRejected(Exception):
    """The token is not one we can accept, and why."""


@dataclass(frozen=True)
class GoogleIdentity:
    email: str
    name: str | None


def is_configured(settings: Settings) -> bool:
    return bool(settings.google_client_id.strip())


def identity_from(settings: Settings, claims: dict[str, object]) -> GoogleIdentity:
    """Accept or refuse a set of claims Google has already vouched for."""
    if claims.get("aud") != settings.google_client_id.strip():
        # Signed by Google, but for another application: somebody replaying a
        # token they were given elsewhere.
        raise GoogleTokenRejected("that Google sign-in was not meant for Sendox")
    if claims.get("iss") not in ISSUERS:
        raise GoogleTokenRejected("that sign-in did not come from Google")
    # `tokeninfo` returns this as the string "true"; a decoded token as a bool.
    if str(claims.get("email_verified")).lower() != "true":
        raise GoogleTokenRejected("Google has not confirmed that email address")
    email = str(claims.get("email") or "").strip()
    if "@" not in email:
        raise GoogleTokenRejected("Google did not share an email address")
    name = str(claims.get("name") or "").strip() or None
    return GoogleIdentity(email=email, name=name)


async def verify(settings: Settings, credential: str) -> GoogleIdentity:
    if not is_configured(settings):
        raise GoogleSignInUnavailable("Google sign-in is not set up")
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.get(TOKENINFO_URL, params={"id_token": credential})
    except httpx.HTTPError as exc:
        raise GoogleSignInUnavailable("could not reach Google to check the sign-in") from exc
    if response.status_code != 200:
        # Expired, tampered with, or not a Google token at all.
        raise GoogleTokenRejected("that Google sign-in has expired — try again")
    try:
        claims = response.json()
    except ValueError as exc:
        raise GoogleSignInUnavailable("Google sent an answer we could not read") from exc
    if not isinstance(claims, dict):
        raise GoogleTokenRejected("that Google sign-in could not be read")
    return identity_from(settings, claims)
