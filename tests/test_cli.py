"""CLI coverage: argument wiring, request mapping, and auth behavior.

Sign-in itself is the shared ``dtc_device_login.issuer`` client, so these
tests stub the CLI's thin seams (``issuer_device_grant`` / ``issuer_refresh``
/ ``issuer_revoke`` / ``api``) instead of the network: every route, method,
and version-guarded body is asserted against a fake transport, and the
credential store is pointed at a temp directory.
"""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

CLI_PATH = Path(__file__).resolve().parent.parent / "cli" / "sched.py"


def load_cli(monkeypatch, tmp_path):
    monkeypatch.setenv("SCHEDULER_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("SCHEDULER_URL", "https://scheduler.test")
    monkeypatch.delenv("SCHEDULER_TOKEN", raising=False)
    spec = importlib.util.spec_from_file_location("sched_cli", CLI_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules["sched_cli"] = module
    spec.loader.exec_module(module)
    return module


class FakeApi:
    """Record (method, route, body); reply from a route map."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def __call__(self, url, profile, method, route, body=None):
        self.calls.append((method, route, body))
        key = (method, route)
        if key not in self.routes:
            raise AssertionError(f"unexpected API call {method} {route}")
        status, payload = self.routes[key]
        if status >= 400:
            error = payload.get("error", {}) if isinstance(payload, dict) else {}
            raise self.error_class(status, error.get("code", ""), error.get("message", ""))
        return payload


def test_whoami_and_status_shape(capsys, monkeypatch, tmp_path):
    cli = load_cli(monkeypatch, tmp_path)
    fake = FakeApi({
        ("GET", "/admin/api/whoami"): (200, {"email": "orin@datatalks.club", "admin": True}),
        ("GET", "/admin/api/overview"): (200, {"upcoming_count": 3, "pending_operations": 0,
                                              "paused": False, "health": {"status": "ok"}}),
        ("GET", "/admin/api/calendar"): (200, {"selected_calendar_id": "cal-1"}),
    })
    fake.error_class = cli.ApiError
    monkeypatch.setattr(cli, "api", fake)
    assert cli.main(["whoami"]) == 0
    assert "orin@datatalks.club" in capsys.readouterr().out
    assert cli.main(["status", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["upcoming_count"] == 3 and payload["calendar"]["status"] == "ok"


def test_types_list_create_update_disable_are_version_guarded(monkeypatch, tmp_path, capsys):
    cli = load_cli(monkeypatch, tmp_path)
    existing = {"id": "et_1", "slug": "chat", "title": "Chat", "visibility": "listed",
                "duration_mode": "fixed", "fixed_duration_min": 30, "version": 4}
    updated = dict(existing, title="Renamed", version=5)
    disabled = dict(existing, visibility="disabled", version=5)
    fake = FakeApi({
        ("GET", "/admin/api/event-types"): (200, {"event_types": [existing]}),
        ("POST", "/admin/api/event-types"): (201, dict(existing, id="et_9", slug="new")),
        ("PUT", "/admin/api/event-types/et_1"): (200, updated),
    })
    fake.error_class = cli.ApiError
    monkeypatch.setattr(cli, "api", fake)

    assert cli.main(["types", "list", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["event_types"][0]["slug"] == "chat"

    assert cli.main(["types", "create", "--title", "New", "--slug", "new",
                     "--duration", "30"]) == 0
    method, route, body = fake.calls[-1]
    assert (method, route) == ("POST", "/admin/api/event-types")
    assert body["fixed_duration_min"] == 30 and body["visibility"] == "unlisted"

    assert cli.main(["types", "update", "chat", "--title", "Renamed"]) == 0
    method, route, body = fake.calls[-1]
    assert route == "/admin/api/event-types/et_1"
    assert body["expected_version"] == 4 and body["title"] == "Renamed"

    fake.routes[("PUT", "/admin/api/event-types/et_1")] = (200, disabled)
    assert cli.main(["types", "disable", "et_1"]) == 0
    method, route, body = fake.calls[-1]
    assert body == {"expected_version": 4, "visibility": "disabled"}


def test_availability_get_and_set_round_trip(monkeypatch, tmp_path, capsys):
    cli = load_cli(monkeypatch, tmp_path)
    schedule = {"id": "default", "name": "Default", "timezone": "Europe/Berlin",
                "weekly_windows": {"1": [["09:00", "17:00"]]}, "version": 2}
    fake = FakeApi({
        ("GET", "/admin/api/schedules"): (200, {"schedules": [schedule]}),
        ("GET", "/admin/api/blocks"): (200, {"blocks": []}),
        ("PUT", "/admin/api/schedules/default"): (200, dict(schedule, version=3)),
    })
    fake.error_class = cli.ApiError
    monkeypatch.setattr(cli, "api", fake)

    assert cli.main(["availability", "get", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["schedule"]["timezone"] == "Europe/Berlin"

    assert cli.main(["availability", "set", "--windows", '{"1": [["10:00", "16:00"]]}',
                     "--timezone", "Europe/Berlin"]) == 0
    method, route, body = fake.calls[-1]
    assert (method, route) == ("PUT", "/admin/api/schedules/default")
    assert body["expected_version"] == 2
    assert body["weekly_windows"] == {"1": [["10:00", "16:00"]]}


def test_unauthenticated_and_forbidden_map_to_exit_3(monkeypatch, tmp_path, capsys):
    cli = load_cli(monkeypatch, tmp_path)

    def refuse(url, profile, method, route, body=None):
        raise cli.ApiError(403, "forbidden", "not a scheduler operator")

    monkeypatch.setattr(cli, "api", refuse)
    assert cli.main(["whoami"]) == 3
    assert "Not allowed" in capsys.readouterr().err

    # Forbidden callers get machine-readable errors under --json.
    assert cli.main(["whoami", "--json"]) == 3
    err = json.loads(capsys.readouterr().out)
    assert err["error"]["code"] == "forbidden"
    assert err["error"]["status"] == 403

    def no_session(url, profile, method, route, body=None):
        raise cli.AuthError("Not signed in. Run `sched login`.")

    monkeypatch.setattr(cli, "api", no_session)
    assert cli.main(["status"]) == 3
    assert "Not signed in" in capsys.readouterr().err
    assert cli.main(["status", "--json"]) == 3
    err = json.loads(capsys.readouterr().out)
    assert err["error"]["code"] == "sign_in_required"


def test_orin_blocks_workflow_is_covered(monkeypatch, tmp_path, capsys):
    """Orin's weekly work: list blocks, add a closure, remove it again."""
    cli = load_cli(monkeypatch, tmp_path)
    block = {"id": "blk_1", "kind": "interval", "start_iso": "2026-12-24T00:00:00+00:00",
             "end_iso": "2026-12-26T00:00:00+00:00", "reason": "Christmas"}
    fake = FakeApi({
        ("GET", "/admin/api/blocks"): (200, {"blocks": [block]}),
        ("POST", "/admin/api/blocks"): (201, block),
        ("DELETE", "/admin/api/blocks/blk_1"): (200, {"ok": True}),
    })
    fake.error_class = cli.ApiError
    monkeypatch.setattr(cli, "api", fake)

    assert cli.main(["blocks", "list", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["blocks"][0]["id"] == "blk_1"

    assert cli.main(["blocks", "add", "--start", block["start_iso"],
                     "--end", block["end_iso"], "--reason", "Christmas",
                     "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["id"] == "blk_1"
    method, route, body = fake.calls[-1]
    assert (method, route) == ("POST", "/admin/api/blocks")
    assert body["reason"] == "Christmas"

    assert cli.main(["blocks", "delete", "blk_1", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"ok": True, "id": "blk_1"}


def test_static_token_env_overrides_stored_session(monkeypatch, tmp_path):
    cli = load_cli(monkeypatch, tmp_path)
    monkeypatch.setenv("SCHEDULER_TOKEN", "static-token")
    token, refreshed = cli.current_token("https://scheduler.test", None)
    assert (token, refreshed) == ("static-token", False)


def test_credential_store_round_trip_and_logout(monkeypatch, tmp_path, capsys):
    cli = load_cli(monkeypatch, tmp_path)
    revoked = []
    monkeypatch.setattr(cli, "issuer_revoke",
                        lambda token, issuer=None: revoked.append(token) or True)
    url = "https://scheduler.test"
    cli.save_profile(url, {"access_token": "a", "refresh_token": "r"})
    assert cli.load_profile(url)["access_token"] == "a"
    assert cli.main(["logout"]) == 0
    assert revoked == ["r"]
    assert cli.load_profile(url) is None


def test_login_uses_the_shared_client_with_the_scheduler_resource(
        monkeypatch, tmp_path, capsys):
    """`sched login` drives the shared device grant (not a second loop) with
    the narrow scheduler resource, and stores the shared session shape."""
    cli = load_cli(monkeypatch, tmp_path)
    granted = {}

    def fake_grant(resource, issuer=None, prompt=None, timeout=None):
        granted["resource"] = resource
        return {"access_token": "a", "refresh_token": "r", "expires_in": 3600}

    monkeypatch.setattr(cli, "issuer_device_grant", fake_grant)
    monkeypatch.setattr(cli, "api",
                        lambda url, profile, method, route, body=None: {"email": "orin@datatalks.club"})
    assert cli.main(["login"]) == 0
    assert granted["resource"] == "https://scheduler.test"
    stored = cli.load_profile("https://scheduler.test")
    assert stored["kind"] == "issuer" and stored["refresh_token"] == "r"
    assert stored["resource"] == "https://scheduler.test"
    assert "orin@datatalks.club" in capsys.readouterr().out


def test_types_create_auto_zoom_passes_location_mode(monkeypatch, tmp_path, capsys):
    """Parity with the console: a 30-minute course chat on automatic Zoom
    sends location_mode=auto_zoom to the existing admin API (no new route)."""
    cli = load_cli(monkeypatch, tmp_path)
    created = {"id": "et_zoom", "slug": "course-chat", "title": "Course chat",
               "visibility": "listed", "duration_mode": "fixed",
               "fixed_duration_min": 30, "location_mode": "auto_zoom",
               "location_text": "", "version": 1}
    fake = FakeApi({("POST", "/admin/api/event-types"): (201, created)})
    fake.error_class = cli.ApiError
    monkeypatch.setattr(cli, "api", fake)

    assert cli.main(["types", "create", "--title", "Course chat",
                     "--slug", "course-chat", "--duration", "30",
                     "--visibility", "listed",
                     "--location-mode", "auto_zoom"]) == 0
    method, route, body = fake.calls[-1]
    assert (method, route) == ("POST", "/admin/api/event-types")
    assert body["location_mode"] == "auto_zoom"
    assert body["fixed_duration_min"] == 30

    # The API's five modes are enforced client-side too.
    with __import__("pytest").raises(SystemExit) as exc:
        cli.main(["types", "create", "--title", "Bad", "--slug", "bad",
                  "--location-mode", "zoom"])
    assert exc.value.code == 2


def test_login_reports_an_unregistered_resource(monkeypatch, tmp_path, capsys):
    """Until DataTalksClub/auth registers the scheduler resource, the shared
    start failure names the fix instead of a bare HTTP status — both as an
    exception from device_login and as a nonzero exit with a diagnostic
    from `sched login` itself."""
    cli = load_cli(monkeypatch, tmp_path)
    from dtc_device_login.issuer import IssuerError
    monkeypatch.setattr(cli, "issuer_device_grant", lambda *a, **k: (_ for _ in ()).throw(
        IssuerError("Device login start failed at https://oauth.test/oauth/device "
                    "(HTTP 400): Unknown or unregistered resource indicator", "start_failed")))
    # device_login converts the shared failure into AuthError, not a traceback
    with pytest.raises(cli.AuthError, match="may not be registered"):
        cli.device_login("https://scheduler.test")
    # ... and `sched login` surfaces it as exit 3 with the diagnostic,
    # machine-readable under --json.
    assert cli.main(["login", "--json"]) == cli.EXIT_AUTH
    err = json.loads(capsys.readouterr().out)
    assert err["error"]["code"] == "sign_in_required"
    assert "may not be registered" in err["error"]["message"]
