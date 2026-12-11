"""Bearer regression coverage: the CLI's shared-issuer tokens.

The contract: RS256, issuer = the shared issuer, audience = this
scheduler's resource, token_use = access, openid scope present. Anything
else — another app's token (wrong aud), a Cognito ID token (wrong iss),
an id_token (wrong use), an expired or tampered token — authenticates
nobody. And authentication alone authorizes nothing: the host allowlist
still decides, for the browser and the CLI alike.
"""

import json
import time
from types import SimpleNamespace

import jwt as pyjwt
import pytest

import admin_handler
from scheduler import bearer, config, security, store


def _rsa_keypair():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    public = key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode()
    return private, public


@pytest.fixture
def keys():
    return _rsa_keypair()


@pytest.fixture
def verified(monkeypatch, keys):
    """Route bearer verification at the test RSA key and test names."""
    private, public = keys
    monkeypatch.setenv("SHARED_ISSUER_URL", "https://oauth.test")
    monkeypatch.setenv("SCHEDULER_RESOURCE", "https://scheduler.test")
    monkeypatch.setattr(
        bearer, "_client",
        lambda: SimpleNamespace(
            get_signing_key_from_jwt=lambda token: SimpleNamespace(key=public)),
    )
    return private


def mint(private, **overrides):
    now = int(time.time())
    claims = {"iss": "https://oauth.test", "aud": "https://scheduler.test",
              "sub": "subject-1", "email": "host@datatalks.club", "email_verified": True,
              "scope": "openid email profile offline_access mcp admin",
              "token_use": "access", "iat": now, "exp": now + 3600}
    claims.update(overrides)
    return pyjwt.encode(claims, private, algorithm="RS256")


def api_event(token):
    return {"rawPath": "/admin/api/whoami",
            "requestContext": {"http": {"method": "GET", "sourceIp": "10.0.0.1"}},
            "queryStringParameters": {}, "headers": {"authorization": f"Bearer {token}"},
            "cookies": [], "body": ""}


def test_valid_cli_token_authenticates(verified):
    claims = bearer.verify(mint(verified))
    assert claims["email"] == "host@datatalks.club"


@pytest.mark.parametrize("mutate", [
    {"aud": "https://ops.dtcdev.click"},       # another app's token
    {"aud": "https://dapier.dtcdev.click"},    # another app's token
    {"aud": "https://hub.dtcdev.click"},
    {"iss": "https://cognito-idp.eu-west-1.amazonaws.com/pool"},  # ID token root
    {"token_use": "id"},                        # an id_token, not access
    {"email_verified": False},                  # unverified / service token
    {"email_verified": "false"},
    {"scope": "mcp admin"},                     # no identity scope
    {"exp": int(time.time()) - 10},             # expired
    {"email": ""},                              # no identity (verify passes, auth fails)
])
def test_wrong_tokens_are_refused(verified, mutate):
    token = mint(verified, **mutate)
    if mutate.get("email") == "":
        # Signature and audience are fine; the email gate still refuses.
        assert bearer.email_from_bearer({"headers": {"authorization": f"Bearer {token}"},
                                         "cookies": []}) is None
    else:
        with pytest.raises(Exception):
            bearer.verify(token)


def test_tampered_signature_is_refused(verified, keys):
    other_private, _ = _rsa_keypair()
    with pytest.raises(Exception):
        bearer.verify(mint(other_private))
    token = mint(verified)
    with pytest.raises(Exception):
        bearer.verify(token[:-4] + "AAAA")


def test_malformed_authorization_is_nobody():
    assert bearer.email_from_bearer({"headers": {}, "cookies": []}) is None
    assert bearer.email_from_bearer(
        {"headers": {"authorization": "Bearer not-a-jwt"}, "cookies": []}) is None
    assert bearer.email_from_bearer(
        {"headers": {"authorization": "Basic abc"}, "cookies": []}) is None


def test_cli_whoami_end_to_end(table, monkeypatch, verified):
    """A valid CLI token reaches the admin API; the allowlist still decides."""
    monkeypatch.setattr(config, "ROOT_ADMINS", frozenset({"host@datatalks.club"}))
    bearer.reset_cache()
    try:
        ok = admin_handler.lambda_handler(api_event(mint(verified)), None)
        assert ok["statusCode"] == 200
        assert json.loads(ok["body"])["email"] == "host@datatalks.club"

        stranger = admin_handler.lambda_handler(
            api_event(mint(verified, email="stranger@datatalks.club")), None)
        assert stranger["statusCode"] == 403
    finally:
        bearer.reset_cache()


def test_allowlisted_operators_and_unrelated_identities(table, monkeypatch, verified):
    """Alexey and Orin are allowed; unrelated identities are refused."""
    monkeypatch.setattr(config, "ROOT_ADMINS",
                        frozenset({"alexey@datatalks.club", "orin@datatalks.club"}))
    assert store.is_admin("Alexey@datatalks.club") is True
    assert store.is_admin("orin@datatalks.club") is True
    assert store.is_admin("stranger@datatalks.club") is False
    assert store.is_admin("") is False

    bearer.reset_cache()
    try:
        for email, status in (("alexey@datatalks.club", 200),
                              ("orin@datatalks.club", 200),
                              ("stranger@datatalks.club", 403)):
            response = admin_handler.lambda_handler(api_event(mint(verified, email=email)), None)
            assert response["statusCode"] == status, email
    finally:
        bearer.reset_cache()


def test_cookie_session_still_works_after_bearer_lands(table, monkeypatch):
    """The browser flow is untouched by the CLI addition."""
    monkeypatch.setattr(config, "ROOT_ADMINS", frozenset({"host@datatalks.club"}))
    cookie = f"{config.SESSION_COOKIE}={security.new_session_token('host@datatalks.club')}"
    event = {"rawPath": "/admin/api/whoami",
             "requestContext": {"http": {"method": "GET", "sourceIp": "10.0.0.1"}},
             "queryStringParameters": {}, "headers": {}, "cookies": [cookie], "body": ""}
    response = admin_handler.lambda_handler(event, None)
    assert response["statusCode"] == 200
    assert json.loads(response["body"])["email"] == "host@datatalks.club"
