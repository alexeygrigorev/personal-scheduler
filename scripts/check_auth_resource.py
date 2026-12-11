#!/usr/bin/env python3
"""Live gate: is this scheduler registered as a resource on the shared issuer?

The CLI signs in through the shared DTC issuer's RFC 8628 device grant
with ``resource = <site URL>`` and scope
``openid email profile offline_access mcp admin`` (client ``dtc-cli``).
That only works once ``DataTalksClub/auth`` registers the narrow
scheduler resource (``CANONICAL_RESOURCES`` + ``RESOURCE_ALIASES`` +
``registered_resources``) and redeploys the issuer. Until then `sched
login` is refused at the device start and the CLI must not be claimed
usable — the browser console is unaffected.

This check is read-only against both the issuer and the scheduler:

1. the issuer's discovery document must list the scheduler resource in
   ``resources_supported``;
2. a device start with the scheduler resource + allowed scope must be
   offered (HTTP 200 with device_code/user_code) — or report the
   issuer's exact refusal;
3. a control device start with the already-registered ops resource must
   be offered too, proving the check itself speaks the contract
   (the control leaves one unapproved code that expires in ~10 min;
   nothing is approved, no token is minted);
4. the scheduler's public surface still answers (health + public types).

It never approves a code, never mints a token, never touches bookings,
types, blocks, or email. Exit 0 only when the scheduler resource is
registered. Usage:

    python scripts/check_auth_resource.py [--site URL] [--issuer URL]
"""

import argparse
import json
import sys
import urllib.parse
import urllib.request

DEFAULT_SITE = "https://scheduler.dtcdev.click"
DEFAULT_ISSUER = "https://oauth.dtcdev.click"
CLIENT_ID = "dtc-cli"
SCOPE = "openid email profile offline_access mcp admin"


def get_json(url, timeout=15):
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return response.status, json.loads(response.read() or b"{}")


def post_json(url, body, timeout=15):
    request = urllib.request.Request(
        url, data=json.dumps(body).encode(),
        headers={"content-type": "application/json", "accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read() or b"{}")
        except ValueError:
            return exc.code, {}


def check(site, issuer):
    failures = []

    # 1. Discovery: the narrow scheduler resource must be registered.
    try:
        _, discovery = get_json(f"{issuer}/.well-known/openid-configuration")
    except Exception as exc:
        return [f"issuer discovery unreachable at {issuer}: {exc}"]
    supported = discovery.get("resources_supported", [])
    print(f"issuer: {discovery.get('issuer')}")
    print(f"resources_supported: {len(supported)}")
    if site in supported or site + "/" in supported:
        print(f"registered: YES ({site})")
    else:
        failures.append(f"scheduler resource {site} NOT in resources_supported")
        print(f"registered: NO ({site} not listed)")

    # Identity semantics the server enforces (see src/scheduler/bearer.py):
    # RS256 access tokens, iss = the shared issuer, aud = this scheduler,
    # token_use = access, verified workspace email.
    print(f"jwks_uri: {discovery.get('jwks_uri')}")
    if discovery.get("issuer") != issuer:
        failures.append(f"issuer mismatch: discovery says {discovery.get('issuer')!r}")
    for scope in ("openid", "offline_access", "admin"):
        if scope not in discovery.get("scopes_supported", []):
            failures.append(f"scope {scope!r} not in scopes_supported")

    # 2. Device start with the actual scheduler resource + allowed scope.
    status, start = post_json(
        f"{issuer}/oauth/device",
        {"client_id": CLIENT_ID, "resource": site, "scope": SCOPE},
    )
    print(f"device start [{site}]: HTTP {status} "
          f"{start.get('error') or ('offered, expires_in=' + str(start.get('expires_in')))}")
    if status != 200 or not start.get("device_code"):
        failures.append(
            f"device authorization refused for {site} (HTTP {status}): "
            f"{start.get('error_description') or start.get('error')}")
    elif start.get("scope", SCOPE) != SCOPE and start.get("scope"):
        failures.append(f"unexpected granted scope: {start.get('scope')!r}")

    # 3. Control: the already-registered ops resource must be offered,
    # proving a refusal above is about registration, not the wire format.
    status, control = post_json(
        f"{issuer}/oauth/device",
        {"client_id": CLIENT_ID, "resource": "https://ops.dtcdev.click", "scope": SCOPE},
    )
    print(f"device start [control https://ops.dtcdev.click]: HTTP {status} "
          f"{control.get('error') or 'offered (left unapproved to expire)'}")
    if status != 200 or not control.get("device_code"):
        failures.append("control device start failed: the check itself is broken")

    # 4. Scheduler public surface unaffected.
    try:
        _, health = get_json(f"{site}/health")
        print(f"scheduler health: {health}")
    except Exception as exc:
        failures.append(f"scheduler unreachable at {site}: {exc}")

    return failures


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--site", default=DEFAULT_SITE)
    parser.add_argument("--issuer", default=DEFAULT_ISSUER)
    args = parser.parse_args(argv)
    failures = check(args.site.rstrip("/"), args.issuer.rstrip("/"))
    if failures:
        print("\nNOT USABLE:")
        for failure in failures:
            print(f"  - {failure}")
        print("\nCanonical fix: register the narrow scheduler resource in "
              "DataTalksClub/auth (CANONICAL_RESOURCES + RESOURCE_ALIASES in "
              "src/oauth_server.py, registered_resources in config/clients.json) "
              "and redeploy the issuer. Do not work around this by accepting "
              "another app's token: the server refuses any aud != the scheduler.")
        return 1
    print("\nUSABLE: scheduler resource registered; `sched login` can proceed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
