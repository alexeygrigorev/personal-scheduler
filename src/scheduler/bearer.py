"""Shared-issuer Bearer verification for the CLI.

Browser sessions keep using the Cognito cookie flow in ``oidc.py`` (audience
= the scheduler's Cognito client, issuer = the user pool). The CLI instead
signs in through the shared DTC issuer (``https://oauth.dtcdev.click``,
RFC 8628 device grant, same as ``dataops login`` / ``dapier auth login``)
and presents the resulting access token as ``Authorization: Bearer`` on the
same admin routes the console uses. One API, one identity model — the CLI
is a second client, not a second backend.

Accepted tokens are narrow: RS256, issuer = the shared issuer, audience =
this scheduler's registered resource, ``token_use`` = ``access``, with the
standard exp/iat/iss/aud/sub claims required. In particular an access token
minted for another API (ops, dapier, hub, …) carries a different ``aud``
and is refused here — presenting some other app's token never authenticates.
Cognito ID tokens are refused too: they arrive over a different trust root
and are only consumed server-side through the authorization-code exchange.
"""

import logging
import os

from . import config

_log = logging.getLogger(__name__)

DEFAULT_SHARED_ISSUER = "https://oauth.dtcdev.click"


def issuer():
    return (os.environ.get("SHARED_ISSUER_URL") or DEFAULT_SHARED_ISSUER).rstrip("/")


def jwks_url():
    return os.environ.get("SHARED_ISSUER_JWKS_URL") or f"{issuer()}/.well-known/jwks.json"


def resource():
    """This API's registered resource indicator (the token audience).

    Defaults to the canonical site URL, which is what gets registered in
    DataTalksClub/auth. ``SCHEDULER_RESOURCE`` points tests and non-prod
    deployments at their own registration without touching the code.
    """
    return (os.environ.get("SCHEDULER_RESOURCE") or config.SITE_URL).rstrip("/")


_jwks_client = None


def _client():
    global _jwks_client
    if _jwks_client is None:
        import jwt

        # PyJWKClient caches keys per instance; keep one per warm container.
        _jwks_client = jwt.PyJWKClient(jwks_url(), cache_keys=True, lifespan=3600)
    return _jwks_client


def reset_cache():
    global _jwks_client
    _jwks_client = None


def verify(token):
    """Verify a shared-issuer access token for this API; return its claims.

    Raises on anything else: wrong issuer, wrong audience, wrong use,
    expiry, bad signature, or a token that is not a JWT at all. Callers
    treat every raise as "unauthenticated" and never inspect the reason
    beyond logging it without the token.
    """
    import jwt

    key = _client().get_signing_key_from_jwt(token)
    claims = jwt.decode(
        token,
        key.key,
        algorithms=["RS256"],
        audience=resource(),
        issuer=issuer(),
        options={"require": ["exp", "iat", "iss", "aud", "sub"]},
    )
    if claims.get("token_use") != "access":
        raise jwt.InvalidTokenError("not a human access token")
    # The issuer only admits verified @datatalks.club Google accounts and
    # stamps email_verified=True on human access tokens (service tokens
    # carry email=None/email_verified=False). Trust the address only when
    # the issuer says it is verified.
    verified = claims.get("email_verified")
    if not (verified is True or str(verified).strip().lower() == "true"):
        raise jwt.InvalidTokenError("email is not verified")
    scope = str(claims.get("scope") or "")
    if "openid" not in scope.split():
        raise jwt.InvalidTokenError("not an identity-bearing token")
    return claims


def bearer_token(event):
    """The ``Authorization: Bearer`` value of a request, or ``""``."""
    headers = event.get("headers") or {}
    value = headers.get("authorization", headers.get("Authorization", ""))
    if not value:
        return ""
    scheme, _, credentials = value.partition(" ")
    if scheme.lower() != "bearer" or not credentials.strip():
        return ""
    return credentials.strip()


def email_from_bearer(event):
    """The signed-in address from a valid shared-issuer token, or None.

    A verified token proves identity only — the caller still applies the
    host allowlist (``store.is_admin``), exactly like the cookie flow, so a
    signed-in non-host identity is refused, never served.
    """
    token = bearer_token(event)
    if not token or token.count(".") != 2:
        return None
    try:
        claims = verify(token)
    except Exception as exc:
        _log.warning("bearer sign-in rejected: %s", type(exc).__name__)
        return None
    email = claims.get("email")
    if not isinstance(email, str) or not email:
        _log.warning("bearer sign-in rejected: no email claim")
        return None
    return email.lower()
