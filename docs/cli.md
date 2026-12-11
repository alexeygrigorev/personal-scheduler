# Personal-scheduler CLI (`cli/sched.py`)

Operator command line for the personal scheduler. It is a second client
for the same API the admin console uses — not a second backend, not a Hub
tool. Every command speaks the scheduler's `/admin/api/*` routes and is
authorized by the same host allowlist as the browser console.

No Hub is involved, at the owner's request: sign-in runs the shared DTC
issuer's device grant directly (`https://oauth.dtcdev.click`, client
`dtc-cli`), the same flow as `dataops login` and `dapier auth login`.

## Install

```bash
uv sync --extra cli   # also installs dtc-shared-auth, the shared sign-in client
uv run --extra cli python cli/sched.py --help
alias sched='uv run --extra cli python /path/to/personal-scheduler/cli/sched.py'
```

The sign-in client lives in `DataTalksClub/auth` and is reused here, not
reimplemented: `dtc_device_login.issuer` (`device_grant`, `refresh`,
`revoke`, `refresh_lock`), installed as the `dtc-shared-auth` package —
the same client `dataops login` and `dapier auth login` use.

## Sign in

```bash
sched login                       # production: https://scheduler.dtcdev.click
sched login --url http://localhost:3000   # local dev
```

`login` starts the shared issuer's RFC 8628 device grant. The CLI prints
a short code and a URL; open the URL in a browser **on a machine you
already trust**, sign in with the workspace Google SSO (the issuer only
admits verified @datatalks.club accounts), and approve the code. The CLI
polls until you confirm, then stores the access and refresh tokens. This
works over SSH, where a loopback redirect would open a browser on the
wrong machine.

Only approve a code you started yourself. The issuer's approval page names
the client, the requested scope, and the session that confirmed it.

## Credentials

Credentials are stored in `~/.config/personal-scheduler/credentials.json`
(`SCHEDULER_CONFIG_DIR` overrides), one entry per site URL. The directory
is mode `0700`, the file `0600`, written atomically through a temp file.
`SCHEDULER_TOKEN` (with `SCHEDULER_URL`) overrides the stored session for
non-interactive use; without it the CLI talks to
`https://scheduler.dtcdev.click`.

Access tokens last one hour and the CLI refreshes them automatically with
the stored single-use refresh token (rotating it on every use). The issuer
owns issuing and revoking: `sched logout` revokes the refresh family at
the issuer and clears the local copy.

Tokens act as the operator who approved them: every allowlist check
behaves exactly as in the web console, and admin writes are audited under
that address (`admin:orin@datatalks.club`, …).

## Commands

`sched --help` lists everything; `sched <group> --help` shows flags and
examples. Every command takes `--json` for machine-readable output and
`--url` to point at another deployment. Exit codes: 0 ok, 1 API error,
2 usage, 3 not signed in / not an operator, 4 not found.

| Command | What it does |
| --- | --- |
| `login`, `logout`, `whoami` | credentials (whoami also proves the allowlist) |
| `status` | bookings load, pause state, calendar health |
| `types list` | meeting types (id, visibility, slug, title) |
| `types create` | create a type (`--title`, `--slug`, `--duration` or `--durations`, `--visibility`, `--description`) |
| `types update` | update by id or slug (re-reads the version, PUT is version-guarded) |
| `types disable` | set `visibility: disabled` (version-guarded; the type leaves the site, bookings keep working) |
| `availability get` | weekly schedule plus one-off blocks |
| `availability set` | replace weekly hours (`--file schedule.json` or `--windows JSON [--timezone TZ]`; version-guarded) |
| `blocks list` / `add` / `delete` | one-off closures |

Taking a type off the site never deletes it (`disabled`, not delete), so
existing bookings and calendar events keep resolving.

Location follows the same five modes the API validates (`fixed_text`,
`fixed_url`, `auto_zoom`, `auto_meet`, `provided_later`); anything else
is rejected before any request is sent. `--location-text` carries the
fixed address or URL and is relevant with `fixed_text`/`fixed_url` — with
an automatic mode the meeting link is generated. Example, mirroring the
console-created 30-minute course chat on automatic Zoom:

```bash
sched types create --title "Course chat" --slug course-chat --duration 30 \
  --visibility listed --location-mode auto_zoom
sched types update course-chat --location-mode auto_zoom
```

## Operators (allowlist)

Scheduler operators are Alexey (host) plus Orin (`orin@datatalks.club`),
explicitly authorized by Alexey for complementary scheduler management
through the same admin operations — without a second host and without
changing which Google Calendar receives bookings.

The allowlist flows through the existing deploy/config lifecycle: the
`RootAdmin` CloudFormation parameter (comma-separated) becomes
`ROOT_ADMIN`, read by `store.is_admin` alongside the table's
`admin_emails`. `scripts/deploy.sh` passes
`RootAdmin=alexey@datatalks.club,orin@datatalks.club` by default
(`ROOT_ADMIN=… scripts/deploy.sh` overrides). A successful shared-auth
sign-in alone still grants nothing: an ordinary community account signs
in and is refused with 403, in the browser and the CLI alike.

## Auth setup dependency (production)

The CLI's device grant needs this scheduler registered as a resource on
the shared issuer, exactly like `https://ops.dtcdev.click` and
`https://dapier.dtcdev.click` are today. That narrow registration
(`CANONICAL_RESOURCES` + `RESOURCE_ALIASES` in `src/oauth_server.py`,
`registered_resources` in `config/clients.json`, issuer redeploy) is
owned by a separate session in `DataTalksClub/auth` and runs in parallel
— this repo is not to edit it. Until that lands, `sched login` fails at
the device start with `invalid_target: Unknown or unregistered resource
indicator: https://scheduler.dtcdev.click` (exit 3, machine-readable
under `--json`), and the browser console is unaffected. `sched login`
is complete only after the resource proof below passes.

Gate it any time without approving anything (read-only; the control
device start is left unapproved to expire):

```bash
uv run python scripts/check_auth_resource.py
```

No scheduler change is needed for that step: the server already expects
`aud = https://scheduler.dtcdev.click` (`SCHEDULER_RESOURCE` overrides).
The server additionally checks `iss`, RS256 via the issuer JWKS,
`token_use = access`, an `openid` scope, a verified workspace email
(`email_verified`, which the issuer stamps on every human token), and the
standard exp/iat/iss/aud/sub claims — tokens minted for any other API
are refused by audience before the allowlist is even consulted. A generic
other-app token is never accepted as a workaround.
