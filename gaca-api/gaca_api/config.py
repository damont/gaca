"""Single source of truth for gaca-api configuration.

Everything reads from `settings`. Values come from the environment (prefixed
GACA_) or a local .env file. This starts tiny on purpose — we add fields
(db_path, redis_url, model, ...) only as a slice actually needs them.
"""
from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # The repo's own .env first (so `gaca-api ...` works from any directory, not just gaca-api/),
    # then the older relative spots; later files win.
    model_config = SettingsConfigDict(
        env_file=(str(Path(__file__).resolve().parents[2] / ".env"), "../.env", ".env"), env_prefix="GACA_", extra="ignore"
    )

    # Requests over this many bytes are refused with 413 (the 2 MiB photo cap plus multipart
    # framing). Used to be nginx's client_max_body_size.
    max_body_bytes: int = 3 * 1024 * 1024

    # Attempts per minute, per client, on the endpoints a stranger can reach without
    # credentials: pairing a device with a code.
    auth_attempts_per_minute: int = 10

    # Browser origins allowed to call the API cross-origin, comma-separated. Empty (the default)
    # means none: the phone app is not a browser, and nothing here is meant to be called from a web page.
    cors_origins: str = ""

    # The address phones reach this server at (e.g. https://gaca.example.com). The server cannot
    # work it out for itself — a Cloudflare tunnel token does not say which hostname it serves — so
    # the installer asks once and saves it. `gaca-api pair` puts it in the QR code.
    public_url: str = ""

    # Interface this service binds to. Loopback by default (safe for local dev);
    # set GACA_API_HOST=0.0.0.0 on the Pi so other machines can reach it.
    api_host: str = "127.0.0.1"

    # Port this service binds to (intentionally uncommon, not 8080/8000).
    api_port: int = 41700

    # Embedded SQLite is the system of record (sessions, messages; later audit,
    # events). One file, no server. Override per deployment with GACA_DB_PATH —
    # e.g. /var/lib/gaca/gaca.db on the Pi.
    db_path: str = "gaca.db"

    # Which engine adapter to load (agent/<engine>/adapter.py). Set via
    # GACA_AGENT_ENGINE — kept out of code so the core names no specific engine.
    # This is the only agent setting that's still app-wide: *which kind* of
    # engine gaca-api knows how to speak to. The host and per-member port/key
    # for a given engine are per-user (UserDoc.agent_host / UserDoc.crew,
    # managed via /api/crew) — every operator brings their own crew rather
    # than sharing one configured for the whole app.
    agent_engine: str = ""

    # Idle timeout (seconds) for the run event stream: if the engine sends no
    # event for this long, the run is treated as failed. Per-event, NOT total —
    # a long but active run won't trip it.
    agent_stream_idle_timeout: float = 180.0

    # Raise an alert when a crew member's scheduled automation fails. gaca-api looks every
    # `automation_watch_seconds`; a failure older than `automation_alert_window_hours` (say, from
    # before it was switched on or while it was down) is not worth a notification now.
    automation_alerts: bool = True
    automation_watch_seconds: float = 60.0
    automation_alert_window_hours: float = 6.0

    # The weekly efficiency review (docs/efficiency.md): once a week gaca-api reads how many model
    # tokens the crew used, works out what would cut that without changing what the crew does, and
    # posts ONE alert with an action per suggestion (none if there is nothing worth doing). It goes
    # out on `efficiency_weekday` (0 = Monday) at or after `efficiency_hour`, in the owner's time zone.
    efficiency_review: bool = True
    # The end-of-day wrap, the weekly look back and the morning release of held alerts (services/attention.py).
    attention_watch: bool = True
    efficiency_weekday: int = 0
    efficiency_hour: int = 8
    # The pay-per-token price the review compares with (USD per million tokens), so a flat plan can
    # be weighed against it. Default: MiniMax-M3.1-Flash on Nebius Token Factory, Nov 2026.
    usage_compare_label: str = "MiniMax-M3.1-Flash on Nebius Token Factory (Nov 2026 prices)"
    usage_compare_input: float = 0.15
    usage_compare_cached: float = 0.015
    usage_compare_output: float = 0.60

    # How gaca-api reaches the machine Hermes runs on, for discovering and creating crew
    # members and reading what a crew member is for. "local": gaca-api runs on that same
    # machine (the supported setup) and reads/acts on HERMES_HOME directly through
    # provisioning/local.py, which can read a fixed set of Hermes files and run only
    # `hermes profile create` / `hermes --version`. "ssh": Hermes is on another machine and
    # each user supplies an SSH login (legacy; stores a private key per user).
    agent_access: Literal["ssh", "local"] = "ssh"
    hermes_home: str = "~/.hermes"
    # The hermes executable for local mode: a name looked up on PATH (and ~/.local/bin) or an
    # absolute path.
    hermes_bin: str = "hermes"
    # The Unix socket of the installer-managed Hermes helper (provisioning/hermes_helper.py). Set
    # by the sandboxed system service, whose filesystem rules Hermes cannot run under; empty
    # (user service, development) = run hermes directly.
    hermes_socket: str = ""
    # Where GACA's Hermes skills live (the repo's `skills/`). Empty = next to this code. Only used to
    # give a newly created or discovered crew member its skills.
    skills_dir: str = ""
    # When the heartbeat check-in runs (a cron expression, Hermes' time zone). Empty = do not set the
    # heartbeat job up. Cost matters: each run is a model call, so the skill gates itself first.
    heartbeat_schedule: str = "*/30 * * * *"

    # --- Push notifications --------------------------------------------
    # Path to a Firebase service-account JSON key (Firebase console → Project
    # settings → Service accounts → Generate new private key). Unlike
    # an inline setting, this IS a secret — a real credential the server signs
    # requests with — so it's a file path, not an inline value, matching how
    # the Cloudflare Tunnel token is handled: never committed, mounted in at
    # deploy time. Push is best-effort everywhere it's used: leaving this
    # unset disables sending (services/push.py no-ops) rather than failing
    # alert creation or delegation, which must never depend on it.
    fcm_credentials_path: str | None = None

    # iPhone push goes straight to Apple (APNs), not through Firebase: token-based
    # auth with a .p8 key from Apple Developer -> Certificates, Identifiers &
    # Profiles -> Keys (Apple Push Notifications service enabled). The key file is
    # a real secret — a path, mounted at deploy time, like the FCM one. iOS push is
    # disabled (services/apns.py no-ops) unless key path, key id and team id are all
    # set; Android/FCM is unaffected either way.
    apns_key_path: str | None = None
    apns_key_id: str | None = None
    apns_team_id: str | None = None
    # The iOS app's bundle id. APNs rejects a token sent under any other topic.
    apns_topic: str = "dev.monts.gaca"

    # --- GACA Cloud link (services/cloud_*.py) ---------------------------
    # The cloud's API address, e.g. https://goodandcheapagent.com/api/v1. EMPTY (the default) = the
    # cloud feature is off: linking answers 409 cloud_not_configured and nothing is ever called. The ONLY
    # place the address comes from: it is copied into the link record when linking starts, and never
    # taken from a request. Must be https unless the dev flag is on.
    cloud_url: str = ""
    cloud_allow_insecure_dev: bool = False
    # What this server calls itself on the cloud's "Linked servers" list. Empty = the hostname.
    cloud_server_name: str = ""
    # Fernet key(s) for the stored cloud token, comma-separated, newest first. Empty = a key file
    # next to the database (created 0600 on first use). See services/cloud_crypto.py.
    cloud_key: str = ""
    # Seconds to wait for the cloud on one call, and to connect. Must stay above the cloud's ~8 s
    # long-poll; a call that asks to wait gets `wait + 10`, up to cloud_max_wait + 10.
    cloud_timeout_seconds: float = 20.0
    cloud_connect_timeout_seconds: float = 5.0
    cloud_max_wait_seconds: int = 25
    # How long a fetched list of cloud gacabits is trusted before asking again.
    cloud_list_ttl_seconds: float = 15.0
    # When the cloud cannot be reached, lists stop asking for this long (and serve the last known
    # rows, marked stale); the list's own calls never wait longer than this to connect.
    cloud_list_backoff_seconds: float = 45.0
    cloud_list_connect_timeout_seconds: float = 3.0
    # The most the cached page HTML (for opening a page while the cloud is down) may take in memory.
    cloud_page_cache_bytes: int = 64 * 1024 * 1024
    # Moving a gacabit to the cloud and bringing it home (services/cloud_move.py). The caps are the
    # cloud's own (bundle-format.md): 12 MiB inflated, 16 MiB gzip. Checked here first so a too-big
    # artifact is told what to trim BEFORE anything is uploaded; the cloud still has the last word.
    cloud_max_bundle_bytes: int = 12 * 1024 * 1024
    cloud_max_transfer_bytes: int = 16 * 1024 * 1024
    # One bundle transfer (the PUT to / GET from S3). Separate from cloud_timeout_seconds, which is for API calls.
    cloud_transfer_timeout_seconds: float = 120.0
    # ... and the WHOLE transfer (a slow drip under the size cap never trips a per-read timeout).
    cloud_transfer_total_seconds: float = 120.0
    # How many times a 503 / lost answer on the import is retried (same upload id), and how long to wait
    # between tries when the cloud gives no Retry-After.
    cloud_import_attempts: int = 4
    cloud_retry_pause_seconds: float = 2.0
    # How long the sealed copy of an artifact kept at move time stays restorable.
    cloud_backup_days: int = 30


settings = Settings()
