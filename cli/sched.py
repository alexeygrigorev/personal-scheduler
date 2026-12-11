#!/usr/bin/env python3
"""Personal-scheduler operator CLI.

A second client for the same scheduler API the admin console uses — not a
second backend. Sign-in runs the shared DTC issuer's RFC 8628 device grant
(``https://oauth.dtcdev.click``, client ``dtc-cli``), exactly like
``dataops login`` and ``dapier auth login``: the CLI prints a short code
and a URL, you approve it in a browser on a machine you trust with your
@datatalks.club account, and the CLI polls until you confirm. This works
over SSH, where a loopback redirect would open a browser on the wrong
machine.

Only approve a code you started yourself.

The sign-in client lives in DataTalksClub/auth and is reused here, not
reimplemented: ``dtc_device_login.issuer`` (``device_grant``, ``refresh``,
``revoke``, ``refresh_lock``), installed as the ``dtc-shared-auth``
package. Every other command speaks the scheduler's ``/admin/api/*``
routes with the stored access token as ``Authorization: Bearer`` and is
authorized by the same host allowlist as the browser console: Alexey plus
explicitly authorized operators (Orin). Tokens are bound to this scheduler
(``aud`` = the site URL), so another app's token is refused here.

Usage:
    sched.py login [--url URL]
    sched.py logout
    sched.py whoami [--json]
    sched.py status [--json]
    sched.py types list [--json]
    sched.py types create --title T --slug S [--duration N | --durations 30,60]
                         [--visibility listed|unlisted] [--description D]
                         [--location-mode fixed_text|fixed_url|auto_zoom|auto_meet|provided_later]
                         [--location-text T] [--json]
    sched.py types update ID [--title T] [--slug S] [--visibility V]
                             [--location-mode M] [--location-text T]
                             [--duration N | --durations 30,60] [--description D] [--json]
    sched.py types disable ID [--json]
    sched.py availability get [--json]
    sched.py availability set (--file schedule.json | --windows JSON [--timezone TZ]) [--json]
    sched.py blocks list [--json]
    sched.py blocks add --start ISO --end ISO [--reason R] [--json]
    sched.py blocks delete ID [--json]

Environment:
    SCHEDULER_URL       site base URL (default https://scheduler.dtcdev.click)
    SCHEDULER_TOKEN     static bearer token (non-interactive; overrides login)
    SCHEDULER_ISSUER    shared issuer (default https://oauth.dtcdev.click)
    SCHEDULER_RESOURCE  token audience (default: the site origin)
    SCHEDULER_CONFIG_DIR credential directory (default ~/.config/personal-scheduler)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

PROG = "sched"
DEFAULT_URL = "https://scheduler.dtcdev.click"
DEFAULT_ISSUER = "https://oauth.dtcdev.click"

# Mirrors the API's LOCATION_MODES (src/scheduler/models.py): the server
# rejects anything else, so argparse enforces the same set client-side.
LOCATION_MODES = ("fixed_text", "fixed_url", "auto_zoom", "auto_meet", "provided_later")


def _shared_client():
    """The shared DTC sign-in client (DataTalksClub/auth, ``dtc-shared-auth``).

    The device loop, refresh, revocation, and the cross-process refresh
    lock live there once; every DTC CLI reuses them. Thin wrappers below
    (``issuer_device_grant`` / ``issuer_refresh`` / ``issuer_revoke``) exist
    so tests can stub the network without touching the shared package.
    """
    try:
        from dtc_device_login import issuer
        return issuer
    except ImportError as exc:
        raise AuthError(
            "The shared DTC sign-in client is missing. Install it with "
            "`pip install \"dtc-shared-auth @ "
            "git+https://github.com/DataTalksClub/auth.git\"` "
            "and run `sched login` again."
        ) from exc


def issuer_device_grant(resource, issuer=None, prompt=None, timeout=None):
    return _shared_client().device_grant(
        resource, issuer=issuer or issuer_base(),
        prompt=prompt, timeout=timeout,
    )


def issuer_refresh(refresh_token, resource, issuer=None):
    return _shared_client().refresh(
        refresh_token, resource, issuer=issuer or issuer_base(),
    )


def issuer_revoke(refresh_token, issuer=None):
    try:
        return _shared_client().revoke(refresh_token, issuer=issuer or issuer_base())
    except Exception:
        return False

EXIT_OK = 0
EXIT_API_ERROR = 1
EXIT_USAGE = 2
EXIT_AUTH = 3
EXIT_NOT_FOUND = 4


class AuthError(Exception):
    pass


class ApiError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code or ""
        self.message = message


# --- local configuration -------------------------------------------------


def config_dir():
    root = os.environ.get("SCHEDULER_CONFIG_DIR")
    if root:
        return Path(root)
    xdg = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(xdg) / "personal-scheduler"


def credentials_path():
    return config_dir() / "credentials.json"


def site_url(args_url=None):
    return str(args_url or os.environ.get("SCHEDULER_URL") or DEFAULT_URL).rstrip("/")


def issuer_base():
    return (os.environ.get("SCHEDULER_ISSUER") or DEFAULT_ISSUER).rstrip("/")


def resource_for(url):
    if os.environ.get("SCHEDULER_RESOURCE"):
        return os.environ["SCHEDULER_RESOURCE"].rstrip("/")
    return url.rstrip("/")


def _read_store():
    try:
        data = json.loads(credentials_path().read_text())
    except (OSError, ValueError):
        return {"profiles": {}}
    return data if isinstance(data, dict) and isinstance(data.get("profiles"), dict) else {"profiles": {}}


def _write_store(store):
    directory = credentials_path().parent
    directory.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        try:
            os.chmod(directory, 0o700)
        except OSError:
            pass
    text = json.dumps(store, indent=2, sort_keys=True) + "\n"
    temporary = directory / f".credentials.{os.getpid()}.tmp"
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write(text)
        os.replace(temporary, credentials_path())
    finally:
        try:
            temporary.unlink()
        except OSError:
            pass
    if os.name != "nt":
        try:
            os.chmod(credentials_path(), 0o600)
        except OSError:
            pass


def load_profile(url):
    return _read_store()["profiles"].get(url)


def save_profile(url, profile):
    store = _read_store()
    store["profiles"][url] = profile
    _write_store(store)


def delete_profile(url):
    store = _read_store()
    if url in store["profiles"]:
        del store["profiles"][url]
        _write_store(store)
        return True
    return False


# --- HTTP -----------------------------------------------------------------


def _read_json(raw):
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


# --- sign-in (shared client) ----------------------------------------------


def _login_error_message(exc):
    """A human sentence for a terminal sign-in failure from the shared loop."""
    from dtc_device_login import DeviceLoginError

    code = getattr(exc, "code", "")
    description = (getattr(exc, "description", "") or "").rstrip(".")
    if isinstance(exc, DeviceLoginError) and code == "access_denied":
        who = description or "The sign-in was denied on the approval page"
        return f"{who}. Nothing was authorized; run `sched login` again if you meant to sign in"
    if code == "expired_token":
        return ("The code expired or was already used (codes last 10 minutes and work once); "
                "run `sched login` again")
    if code == "network_error":
        return (f"{str(exc).rstrip('.')}. Check your network/VPN "
                "and run `sched login` again")
    if code == "timeout":
        return ("Timed out waiting for approval; nobody approved the code in the browser. If the page "
                "said the Google account is not allowed, sign in there with your @datatalks.club "
                "account. Run `sched login` again")
    if code == "start_failed" and "resource" in f"{description} {exc}".lower():
        return (f"{exc} — the scheduler resource may not be registered "
                "on the shared issuer yet (see docs/cli.md)")
    if description:
        return f"Sign-in failed ({code}): {description}. Run `sched login` again"
    return f"Sign-in failed: {str(exc).rstrip('.')}. Run `sched login` again"


def device_login(resource, issuer=None, timeout=None):
    """Run the shared-issuer device grant; return the token payload."""
    try:
        return issuer_device_grant(
            resource, issuer=issuer,
            prompt=lambda text: print(text, flush=True),
            timeout=timeout,
        )
    except AuthError:
        raise
    except Exception as exc:
        raise AuthError(_login_error_message(exc)) from None


def refresh_session(url, profile, issuer=None):
    """Rotate the single-use refresh token; persist and return the session.

    The rotation runs under the shared ``refresh_lock`` beside the
    credential file, and the store is re-read inside the lock: another
    process may already have rotated, and its new refresh token is then
    the only valid one.
    """
    if not profile.get("refresh_token"):
        raise AuthError("No refreshable session. Run `sched login` again.")
    from dtc_device_login import issuer as issuer_mod

    presented = profile["refresh_token"]
    resource = profile.get("resource", "") or resource_for(url)
    base_issuer = issuer or profile.get("issuer") or issuer_base()
    with issuer_mod.refresh_lock(credentials_path()):
        stored = load_profile(url)
        if (stored and stored.get("refresh_token")
                and stored.get("refresh_token") != presented):
            return stored
        try:
            payload = issuer_refresh(presented, resource, issuer=base_issuer)
        except AuthError:
            raise
        except Exception as exc:
            raise AuthError(
                f"The issuer refused the session refresh ({getattr(exc, 'code', '') or 'error'}). "
                "Run `sched login` again.") from None
        updated = profile_from_payload(payload)
        save_profile(url, updated)
        return updated


def profile_from_payload(payload):
    """The stored-session shape, built by the shared client (no secrets beyond tokens)."""
    return _shared_client().session_from_tokens(payload)


def current_token(url, profile):
    """A usable access token: static env override, else the stored session."""
    static = os.environ.get("SCHEDULER_TOKEN")
    if static:
        return static.strip(), False
    if not profile or not profile.get("access_token"):
        raise AuthError("Not signed in. Run `sched login`.")
    if int(profile.get("expires_at") or 0) <= int(time.time()) + 60:
        refreshed = refresh_session(url, profile)
        return refreshed["access_token"], True
    return profile["access_token"], False


# --- API client ------------------------------------------------------------


def api_request(url, profile, method, route, body=None, _retried=False):
    token, _ = current_token(url, profile)
    address = f"{url}{route}"
    payload = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        address, data=payload,
        headers={"accept": "application/json",
                 "content-type": "application/json",
                 "authorization": f"Bearer {token}"},
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, _read_json(response.read())
    except urllib.error.HTTPError as exc:
        parsed = _read_json(exc.read())
        if exc.code == 401 and profile and not _retried and not os.environ.get("SCHEDULER_TOKEN"):
            # The token may have expired mid-flight: rotate once and retry.
            try:
                refreshed = refresh_session(url, profile)
            except AuthError:
                raise ApiError(401, "sign_in_required", "Sign in again (`sched login`).")
            return api_request(url, refreshed, method, route, body, _retried=True)
        error = parsed.get("error") if isinstance(parsed, dict) else None
        code = error.get("code") if isinstance(error, dict) else ""
        message = error.get("message") if isinstance(error, dict) else str(parsed)[:300]
        raise ApiError(exc.code, code, message or f"HTTP {exc.code}")


def api(url, profile, method, route, body=None):
    status, data = api_request(url, profile, method, route, body)
    if status >= 400:
        error = data.get("error") if isinstance(data, dict) else None
        code = error.get("code") if isinstance(error, dict) else ""
        message = error.get("message") if isinstance(error, dict) else ""
        raise ApiError(status, code, message or f"HTTP {status}")
    return data


# --- output ----------------------------------------------------------------


def emit(payload, as_json):
    if as_json:
        print(json.dumps(payload, indent=2, sort_keys=True))
        return payload
    return payload


def show_types(items):
    for item in items:
        print(f"{item.get('id')}  {item.get('visibility', ''):9} "
              f"{item.get('slug', ''):12} {item.get('title', '')}")


def show_schedule(schedule):
    print(f"id:       {schedule.get('id')}")
    print(f"name:     {schedule.get('name', '')}")
    print(f"timezone: {schedule.get('timezone', '')}")
    print(f"version:  {schedule.get('version')}")
    print("weekly_windows:")
    for day in sorted((schedule.get("weekly_windows") or {}), key=str):
        windows = schedule["weekly_windows"][day]
        print(f"  {day}: " + (", ".join(f"{a}-{b}" for a, b in windows) if windows else "—"))


# --- commands ---------------------------------------------------------------


def cmd_login(args):
    url = site_url(args.url)
    resource = resource_for(url)
    try:
        payload = device_login(resource)
        profile = profile_from_payload(payload)
        # The shared client reads resource back from the token's aud; keep
        # the requested resource when the payload carries none.
        profile["resource"] = profile.get("resource") or resource
        identity = api(url, profile, "GET", "/admin/api/whoami")
    except AuthError as exc:
        return report_auth(str(exc), args.json)
    except ApiError as exc:
        return report_api(exc, args.json)
    if identity.get("email"):
        profile["email"] = identity["email"]
    save_profile(url, profile)
    who = profile.get("email") or "unknown user"
    if args.json:
        print(json.dumps({"email": profile.get("email"), "url": url}, indent=2))
    else:
        print(f"\n  Signed in as {who}.")
        print(f"  Session stored in {credentials_path()} (refreshable until revoked).")
    return EXIT_OK


def cmd_logout(args):
    url = site_url(args.url)
    profile = load_profile(url)
    if os.environ.get("SCHEDULER_TOKEN"):
        print("SCHEDULER_TOKEN is set; unset it to drop the environment credential.")
        return EXIT_OK
    if not profile:
        print("Not signed in.")
        return EXIT_OK
    if profile.get("refresh_token"):
        issuer_revoke(profile["refresh_token"], issuer=profile.get("issuer"))
    delete_profile(url)
    print("Signed out and revoked this machine's session at the issuer.")
    return EXIT_OK


def cmd_whoami(args):
    url = site_url(args.url)
    try:
        data = api(url, load_profile(url), "GET", "/admin/api/whoami")
    except AuthError as exc:
        return report_auth(str(exc), args.json)
    except ApiError as exc:
        return report_api(exc, args.json)
    if args.json:
        print(json.dumps({**data, "url": url}, indent=2, sort_keys=True))
    else:
        print(f"{data.get('email')}  (admin of {url})")
    return EXIT_OK


def cmd_status(args):
    url = site_url(args.url)
    profile = load_profile(url)
    try:
        overview = api(url, profile, "GET", "/admin/api/overview")
        calendar = api(url, profile, "GET", "/admin/api/calendar")
    except AuthError as exc:
        return report_auth(str(exc), args.json)
    except ApiError as exc:
        return report_api(exc, args.json)
    payload = {"upcoming_count": overview.get("upcoming_count"),
               "pending_operations": overview.get("pending_operations"),
               "paused": overview.get("paused"),
               "calendar": {"status": (overview.get("health") or {}).get("status", "unknown"),
                            "selected_calendar_id": calendar.get("selected_calendar_id", ""),
                            "last_check": calendar.get("last_check", "")}}
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(f"upcoming (60d):  {payload['upcoming_count']}")
        print(f"pending ops:     {payload['pending_operations']}")
        print(f"new bookings:    {'paused' if payload['paused'] else 'open'}")
        print(f"calendar:        {payload['calendar']['status']}"
              f" ({payload['calendar']['selected_calendar_id'] or 'no calendar selected'})")
    return EXIT_OK


def report_auth(message, as_json=False):
    """Auth failures: human text on stderr, or a machine-readable error object."""
    if as_json:
        print(json.dumps({"error": {"code": "sign_in_required", "message": message}},
                         indent=2, sort_keys=True))
    else:
        print(message, file=sys.stderr)
    return EXIT_AUTH


def report_api(exc, as_json=False):
    if as_json:
        print(json.dumps({"error": {"code": exc.code or "request_failed",
                                    "message": exc.message,
                                    "status": exc.status}},
                         indent=2, sort_keys=True))
    elif exc.status == 401:
        print(f"Not signed in ({exc.message}). Run `sched login`.", file=sys.stderr)
    elif exc.status == 403:
        print(f"Not allowed: this account is not a scheduler operator ({exc.message}).",
              file=sys.stderr)
    elif exc.status == 404:
        print(f"Not found: {exc.message}", file=sys.stderr)
    else:
        print(f"Request failed ({exc.code or exc.status}): {exc.message}", file=sys.stderr)
    if exc.status == 401 or exc.status == 403:
        return EXIT_AUTH
    if exc.status == 404:
        return EXIT_NOT_FOUND
    return EXIT_API_ERROR


def find_type(url, profile, ref):
    data = api(url, profile, "GET", "/admin/api/event-types")
    for item in data.get("event_types", []):
        if item.get("id") == ref or item.get("slug") == ref:
            return item
    raise ApiError(404, "unknown_type", f"Unknown meeting type '{ref}'.")


def cmd_types_list(args):
    url = site_url(args.url)
    try:
        data = api(url, load_profile(url), "GET", "/admin/api/event-types")
    except AuthError as exc:
        return report_auth(str(exc), args.json)
    except ApiError as exc:
        return report_api(exc, args.json)
    items = data.get("event_types", [])
    if args.json:
        print(json.dumps({"event_types": items}, indent=2, sort_keys=True))
    else:
        show_types(items)
    return EXIT_OK


def parse_durations(args):
    if args.durations:
        try:
            values = [int(part) for part in str(args.durations).split(",") if part.strip()]
        except ValueError:
            print("--durations must be comma-separated minutes, e.g. 30,60,90.", file=sys.stderr)
            raise SystemExit(EXIT_USAGE)
        return "selectable", None, sorted(values)
    return "fixed", int(args.duration), []


def cmd_types_create(args):
    url = site_url(args.url)
    profile = load_profile(url)
    try:
        duration_mode, fixed, allowed = parse_durations(args)
        body = {"title": args.title, "slug": args.slug, "description": args.description or "",
                "duration_mode": duration_mode, "visibility": args.visibility}
        if duration_mode == "fixed":
            body["fixed_duration_min"] = fixed
        else:
            body["allowed_durations"] = allowed
        if args.location_mode is not None:
            body["location_mode"] = args.location_mode
        if args.location_text is not None:
            body["location_text"] = args.location_text
        if (args.location_mode in ("auto_zoom", "auto_meet", "provided_later")
                and args.location_text):
            print("Note: with an automatic/location-later mode the meeting link is "
                  "generated; location text is kept on the type but not used as the link.",
                  file=sys.stderr)
        created = api(url, profile, "POST", "/admin/api/event-types", body)
    except AuthError as exc:
        return report_auth(str(exc), args.json)
    except ApiError as exc:
        return report_api(exc, args.json)
    if args.json:
        print(json.dumps(created, indent=2, sort_keys=True))
    else:
        print(f"created {created.get('id')}  ({created.get('slug')})")
    return EXIT_OK


def cmd_types_update(args):
    url = site_url(args.url)
    profile = load_profile(url)
    try:
        current = find_type(url, profile, args.ref)
        body = {"expected_version": current.get("version", 0)}
        for key in ("title", "slug", "description", "visibility",
                    "location_mode", "location_text"):
            value = getattr(args, key, None)
            if value is not None:
                body[key] = value
        if args.duration is not None or args.durations is not None:
            duration_mode, fixed, allowed = parse_durations(args)
            body["duration_mode"] = duration_mode
            if duration_mode == "fixed":
                body["fixed_duration_min"] = fixed
                body["allowed_durations"] = []
            else:
                body["allowed_durations"] = allowed
        if len(body) == 1:
            print("Nothing to change.", file=sys.stderr)
            return EXIT_USAGE
        if (args.location_mode in ("auto_zoom", "auto_meet", "provided_later")
                and args.location_text):
            print("Note: with an automatic/location-later mode the meeting link is "
                  "generated; location text is kept on the type but not used as the link.",
                  file=sys.stderr)
        updated = api(url, profile, "PUT", f"/admin/api/event-types/{current['id']}", body)
    except AuthError as exc:
        return report_auth(str(exc), args.json)
    except ApiError as exc:
        if exc.status == 409:
            print(f"Stale revision: {exc.message} Re-run to reload and retry.",
                  file=sys.stderr)
            return EXIT_API_ERROR
        return report_api(exc, args.json)
    if args.json:
        print(json.dumps(updated, indent=2, sort_keys=True))
    else:
        print(f"updated {updated.get('id')}  (version {updated.get('version')})")
    return EXIT_OK


def cmd_types_disable(args):
    url = site_url(args.url)
    profile = load_profile(url)
    try:
        current = find_type(url, profile, args.ref)
        updated = api(url, profile, "PUT", f"/admin/api/event-types/{current['id']}",
                      {"expected_version": current.get("version", 0),
                       "visibility": "disabled"})
    except AuthError as exc:
        return report_auth(str(exc), args.json)
    except ApiError as exc:
        return report_api(exc, args.json)
    if args.json:
        print(json.dumps(updated, indent=2, sort_keys=True))
    else:
        print(f"disabled {updated.get('id')}  ({updated.get('slug')})")
    return EXIT_OK


def cmd_availability_get(args):
    url = site_url(args.url)
    try:
        data = api(url, load_profile(url), "GET", "/admin/api/schedules")
        blocks = api(url, load_profile(url), "GET", "/admin/api/blocks")
    except AuthError as exc:
        return report_auth(str(exc), args.json)
    except ApiError as exc:
        return report_api(exc, args.json)
    schedules = data.get("schedules", [])
    schedule = schedules[0] if schedules else {}
    if args.json:
        print(json.dumps({"schedule": schedule, "blocks": blocks.get("blocks", [])},
                         indent=2, sort_keys=True))
    else:
        show_schedule(schedule)
        items = blocks.get("blocks", [])
        print(f"\nblocks: {len(items)}")
        for block in items:
            print(f"  {block.get('id')}  {block.get('kind', '')}  "
                  f"{block.get('start_iso', '')}/{block.get('end_iso', '')}"
                  f"{block.get('full_day_date', '')}  {block.get('reason', '')}")
    return EXIT_OK


def cmd_availability_set(args):
    url = site_url(args.url)
    profile = load_profile(url)
    try:
        data = api(url, profile, "GET", "/admin/api/schedules")
        schedules = data.get("schedules", [])
        if not schedules:
            print("No schedule found.", file=sys.stderr)
            return EXIT_NOT_FOUND
        current = schedules[0]
        if args.file:
            patch = json.loads(Path(args.file).read_text())
            if not isinstance(patch, dict):
                raise ValueError("schedule file must hold a JSON object")
        else:
            patch = {"weekly_windows": json.loads(args.windows)}
            if args.timezone:
                patch["timezone"] = args.timezone
        body = dict(current)
        body.update(patch)
        body["expected_version"] = current.get("version", 0)
        updated = api(url, profile, "PUT", f"/admin/api/schedules/{current['id']}", body)
    except (OSError, ValueError) as exc:
        if args.json:
            print(json.dumps({"error": {"code": "invalid_input",
                                        "message": f"Bad schedule input: {exc}"}},
                             indent=2, sort_keys=True))
        else:
            print(f"Bad schedule input: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except AuthError as exc:
        return report_auth(str(exc), args.json)
    except ApiError as exc:
        return report_api(exc, args.json)
    if args.json:
        print(json.dumps(updated, indent=2, sort_keys=True))
    else:
        show_schedule(updated)
    return EXIT_OK


def cmd_blocks_list(args):
    url = site_url(args.url)
    try:
        data = api(url, load_profile(url), "GET", "/admin/api/blocks")
    except AuthError as exc:
        return report_auth(str(exc), args.json)
    except ApiError as exc:
        return report_api(exc, args.json)
    if args.json:
        print(json.dumps(data, indent=2, sort_keys=True))
    else:
        for block in data.get("blocks", []):
            print(f"{block.get('id')}  {block.get('start_iso', '')}–{block.get('end_iso', '')}"
                  f"  {block.get('reason', '')}")
    return EXIT_OK


def cmd_blocks_add(args):
    url = site_url(args.url)
    try:
        created = api(url, load_profile(url), "POST", "/admin/api/blocks",
                      {"start_iso": args.start, "end_iso": args.end,
                       "reason": args.reason or ""})
    except AuthError as exc:
        return report_auth(str(exc), args.json)
    except ApiError as exc:
        return report_api(exc, args.json)
    if args.json:
        print(json.dumps(created, indent=2, sort_keys=True))
    else:
        print(f"blocked {created.get('id')}")
    return EXIT_OK


def cmd_blocks_delete(args):
    url = site_url(args.url)
    try:
        api(url, load_profile(url), "DELETE", f"/admin/api/blocks/{args.id}", None)
    except AuthError as exc:
        return report_auth(str(exc), args.json)
    except ApiError as exc:
        return report_api(exc, args.json)
    if args.json:
        print(json.dumps({"ok": True, "id": args.id}))
    else:
        print(f"removed {args.id}")
    return EXIT_OK


# --- argument parsing ------------------------------------------------------


def add_common(parser):
    parser.add_argument("--url", default=None, help="Site base URL")
    parser.add_argument("--json", action="store_true", help="Machine-readable output")


def add_location_args(parser):
    parser.add_argument("--location-mode", dest="location_mode", default=None,
                        choices=LOCATION_MODES,
                        help="Where the meeting happens; auto_zoom/auto_meet "
                             "generate the link, provided_later fills it in afterwards")
    parser.add_argument("--location-text", dest="location_text", default=None,
                        help="Fixed address or URL (used with fixed_text/fixed_url)")


def add_duration_args(parser):
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--duration", type=int, default=None,
                       help="Fixed length in minutes (default 30 on create)")
    group.add_argument("--durations", default=None,
                       help="Comma-separated selectable lengths, e.g. 30,60,90")


def build_parser():
    parser = argparse.ArgumentParser(prog=PROG, description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    login = sub.add_parser("login", help="Sign in through the shared issuer (device grant)")
    login.add_argument("--url", default=None)
    login.add_argument("--json", action="store_true")
    login.set_defaults(func=cmd_login)

    logout = sub.add_parser("logout", help="Revoke the session and forget it locally")
    logout.add_argument("--url", default=None)
    logout.set_defaults(func=cmd_logout)

    whoami = sub.add_parser("whoami", help="Show the signed-in operator")
    add_common(whoami)
    whoami.set_defaults(func=cmd_whoami)

    status = sub.add_parser("status", help="Bookings, pause state, calendar health")
    add_common(status)
    status.set_defaults(func=cmd_status)

    types = sub.add_parser("types", help="Meeting types")
    tsub = types.add_subparsers(dest="types_command", required=True)

    tlist = tsub.add_parser("list", help="List meeting types")
    add_common(tlist)
    tlist.set_defaults(func=cmd_types_list)

    tcreate = tsub.add_parser("create", help="Create a meeting type")
    add_common(tcreate)
    tcreate.add_argument("--title", required=True)
    tcreate.add_argument("--slug", required=True)
    tcreate.add_argument("--visibility", default="unlisted",
                         choices=["listed", "unlisted", "disabled"])
    tcreate.add_argument("--description", default="")
    add_location_args(tcreate)
    add_duration_args(tcreate)
    tcreate.set_defaults(func=cmd_types_create)

    tupdate = tsub.add_parser("update", help="Update a meeting type (id or slug)")
    add_common(tupdate)
    tupdate.add_argument("ref", help="Type id or slug")
    tupdate.add_argument("--title", default=None)
    tupdate.add_argument("--slug", default=None)
    tupdate.add_argument("--visibility", default=None,
                         choices=["listed", "unlisted", "disabled"])
    tupdate.add_argument("--description", default=None)
    add_location_args(tupdate)
    add_duration_args(tupdate)
    tupdate.set_defaults(func=cmd_types_update)

    tdisable = tsub.add_parser("disable", help="Take a meeting type off the site (id or slug)")
    add_common(tdisable)
    tdisable.add_argument("ref", help="Type id or slug")
    tdisable.set_defaults(func=cmd_types_disable)

    avail = sub.add_parser("availability", help="Weekly hours and blocks")
    asub = avail.add_subparsers(dest="availability_command", required=True)

    aget = asub.add_parser("get", help="Show the schedule and blocks")
    add_common(aget)
    aget.set_defaults(func=cmd_availability_get)

    aset = asub.add_parser("set", help="Replace weekly hours (version-guarded)")
    add_common(aset)
    aset.add_argument("--file", default=None, help="JSON file with schedule fields")
    aset.add_argument("--windows", default=None,
                      help='Weekly windows JSON, e.g. \'{"1":[["09:00","17:00"]]}\'')
    aset.add_argument("--timezone", default=None, help="Schedule timezone")
    aset.set_defaults(func=cmd_availability_set)

    blocks = sub.add_parser("blocks", help="One-off closures")
    bsub = blocks.add_subparsers(dest="blocks_command", required=True)

    blist = bsub.add_parser("list", help="List blocks")
    add_common(blist)
    blist.set_defaults(func=cmd_blocks_list)

    badd = bsub.add_parser("add", help="Add a block")
    add_common(badd)
    badd.add_argument("--start", required=True)
    badd.add_argument("--end", required=True)
    badd.add_argument("--reason", default="")
    badd.set_defaults(func=cmd_blocks_add)

    bdelete = bsub.add_parser("delete", help="Remove a block")
    add_common(bdelete)
    bdelete.add_argument("id")
    bdelete.set_defaults(func=cmd_blocks_delete)

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "duration", None) is None and getattr(args, "durations", None) is None:
        if getattr(args, "func", None) == cmd_types_create:
            args.duration = 30
    # `availability set` needs one input source; argparse can't express that.
    if getattr(args, "func", None) == cmd_availability_set and not args.file and not args.windows:
        parser.error("availability set needs --file or --windows")
    try:
        return args.func(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
