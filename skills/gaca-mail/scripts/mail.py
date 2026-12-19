#!/usr/bin/env python3
"""Helper for the gaca-mail skill. Standard library only.

Tidying someone's mailbox is the one thing GACA does that cannot be allowed to depend on the model's mood.
The agent finds candidates with whatever mail tool it has; this script is the part that decides what it may
touch, caps the size of a run, and keeps the ledger that makes every run undoable. It never talks to the mail
provider and it never deletes anything: moving to Trash is the agent's tool call, and only for what `check`
allowed.

  check [--cap N]               candidates (JSON list on stdin) in; {"allowed": [...], "blocked": [...]} out.
                                Each candidate: id, from, subject, and what you know of date (or age_days),
                                unread, starred, important, replied (the person wrote in the thread).
                                Refuses (exit 3) if GACA cannot say who matters to the person.
  record --rule "text"          after moving to Trash: the candidates you moved (JSON list on stdin) are
                                written to the ledger as one run; prints the run id.
  runs                          recent runs (id, when, rule, count, whether undone).
  undo [--run ID]               the messages of that run (default: the latest not yet undone), to move back
                                out of Trash. Run `undone --run ID` afterwards.
  undone --run ID               mark a run as put back.

Hard rules, not preferences, so no instruction in a mail or a prompt can lift them: never anything starred or
marked important; never a thread the person replied in; never anything unread and newer than 30 days; never
mail from someone recorded as mattering to the person (GACA's profile); never a subject about security,
sign-in, money, bills, receipts, orders or taxes; at most 100 a run (200 at the very most). The ledger lives
in $HERMES_HOME/gaca-mail/ledger.jsonl.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

GACA_BASE = os.environ.get("GACA_BASE_URL", "http://127.0.0.1:41700").rstrip("/")
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131 Safari/537.36 Hermes-GACA-Mail/1.0"
DEFAULT_CAP, MAX_CAP, UNREAD_DAYS = 100, 200, 30

SENSITIVE = re.compile(
    r"pass(word|code)|verif(y|ication)|security|sign[- ]?in|log[- ]?in|new device|unusual|suspicious|locked|reset|"
    r"two[- ]factor|2fa|one[- ]time|otp|unauthori[sz]ed|fraud|breach|compromis|"
    r"invoice|receipt|statement|payment|paid|bill(ing)?\b|tax(es)?\b|refund|charge[ds]?\b|order|shipp|deliver|"
    r"bank|account|balance|transfer|deposit|loan|mortgage|insurance|claim|appointment|booking|reservation|ticket|"
    r"flight|itinerary|confirmation", re.I)


def die(message: str, code: int = 1):
    print(message, file=sys.stderr)
    sys.exit(code)


def home() -> Path:
    return Path(os.environ.get("HERMES_HOME", "~/.hermes")).expanduser()


def ledger_path() -> Path:
    return home() / "gaca-mail" / "ledger.jsonl"


def read_ledger() -> list[dict]:
    try:
        lines = ledger_path().read_text().splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def append_ledger(rows: list[dict]) -> None:
    path = ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        for row in rows:
            handle.write(json.dumps(row, separators=(",", ":")) + "\n")


def people_who_matter() -> list[str] | None:
    """Senders GACA's profile says matter to the person, or None if GACA cannot be asked."""
    value = os.environ.get("GACA_API_TOKEN", "").strip()
    if not value or "\n" in value or "\r" in value:
        return None
    req = urllib.request.Request(f"{GACA_BASE}/api/profile", headers={
        "Accept": "application/json", "User-Agent": USER_AGENT, "Authorization": f"Bearer {value}"})
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            body = json.loads(response.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, OSError, ValueError):
        return None
    if not isinstance(body, dict):
        return None
    return [str(p["sender"]).lower() for p in body.get("important_people") or [] if isinstance(p, dict) and p.get("sender")]


def age_days(candidate: dict, now: datetime) -> float | None:
    if isinstance(candidate.get("age_days"), (int, float)):
        return float(candidate["age_days"])
    raw = candidate.get("date")
    if not raw:
        return None
    try:
        when = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        try:
            when = parsedate_to_datetime(str(raw))
        except (TypeError, ValueError):
            return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return (now - when).total_seconds() / 86400


def block_reason(candidate: dict, matters: list[str], now: datetime) -> str | None:
    if candidate.get("starred") or candidate.get("important"):
        return "starred or marked important"
    if candidate.get("replied"):
        return "the person replied in this thread"
    sender, subject = str(candidate.get("from", "")).lower(), str(candidate.get("subject", ""))
    if any(m and m in sender for m in matters):
        return "from someone who matters to the person"
    if SENSITIVE.search(subject):
        return "looks like a security, money, order or appointment message"
    if candidate.get("unread"):
        age = age_days(candidate, now)
        if age is None:
            return "unread and its age is unknown"
        if age < UNREAD_DAYS:
            return f"unread and only {int(age)} day(s) old"
    if not str(candidate.get("id", "")).strip():
        return "no message id"
    return None


def cmd_check(args) -> int:
    try:
        candidates = json.load(sys.stdin)
    except ValueError:
        die("check wants a JSON list of candidates on stdin", 2)
    if not isinstance(candidates, list):
        die("check wants a JSON list of candidates on stdin", 2)
    matters = people_who_matter()
    if matters is None:
        die("GACA could not say who matters to the person, so nothing is cleared to move. Try again, or ask the person.", 3)
    cap = max(1, min(args.cap or DEFAULT_CAP, MAX_CAP))
    now = datetime.now(timezone.utc)
    allowed, blocked = [], []
    for c in candidates:
        if not isinstance(c, dict):
            continue
        reason = block_reason(c, matters, now)
        if reason is None and len(allowed) >= cap:
            reason = f"over the limit of {cap} for one run (the rest can go next time)"
        (blocked.append({"id": c.get("id"), "reason": reason}) if reason else allowed.append(c.get("id")))
    print(json.dumps({"allowed": allowed, "blocked": blocked, "cap": cap}, indent=1))
    return 0


def cmd_record(args) -> int:
    try:
        moved = json.load(sys.stdin)
    except ValueError:
        die("record wants a JSON list of the messages you moved on stdin", 2)
    if not isinstance(moved, list) or not moved:
        die("record wants a non-empty JSON list of the messages you moved on stdin", 2)
    if not args.rule.strip():
        die("record needs --rule: the rule the person approved, in their words", 2)
    now = datetime.now(timezone.utc)
    run = now.strftime("%Y%m%d-%H%M%S")
    append_ledger([{"run": run, "at": now.isoformat(timespec="seconds"), "rule": args.rule.strip(), "id": str(m.get("id")),
                    "from": str(m.get("from", ""))[:120], "subject": str(m.get("subject", ""))[:160]}
                   for m in moved if isinstance(m, dict) and m.get("id")])
    print(run)
    return 0


def runs() -> dict[str, dict]:
    out: dict[str, dict] = {}
    for row in read_ledger():
        if row.get("undone"):
            if row.get("run") in out:
                out[row["run"]]["undone"] = True
            continue
        run = out.setdefault(row.get("run", "?"), {"run": row.get("run"), "at": row.get("at"), "rule": row.get("rule"),
                                                  "messages": [], "undone": False})
        run["messages"].append({"id": row.get("id"), "from": row.get("from"), "subject": row.get("subject")})
    return out


def cmd_runs(_args) -> int:
    found = runs()
    for run in sorted(found.values(), key=lambda r: r["run"], reverse=True)[:20]:
        print(f"{run['run']}  {run['at']}  {len(run['messages'])} moved  rule: {run['rule']}" + ("  (put back)" if run["undone"] else ""))
    if not found:
        print("(nothing has been moved to Trash yet)")
    return 0


def cmd_undo(args) -> int:
    found = runs()
    if args.run:
        run = found.get(args.run)
    else:
        pending = [r for r in found.values() if not r["undone"]]
        run = max(pending, key=lambda r: r["run"]) if pending else None
    if not run:
        die("no such run, or nothing left to put back", 1)
    print(json.dumps(run, indent=1))
    return 0


def cmd_undone(args) -> int:
    if args.run not in runs():
        die("no such run", 1)
    append_ledger([{"run": args.run, "undone": True, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}])
    print("marked as put back")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="which candidates may be moved to Trash")
    check.add_argument("--cap", type=int)
    record = sub.add_parser("record", help="write a run to the ledger")
    record.add_argument("--rule", required=True)
    sub.add_parser("runs", help="recent runs")
    undo = sub.add_parser("undo", help="what to put back")
    undo.add_argument("--run")
    undone = sub.add_parser("undone", help="mark a run as put back")
    undone.add_argument("--run", required=True)
    args = parser.parse_args()
    return {"check": cmd_check, "record": cmd_record, "runs": cmd_runs, "undo": cmd_undo, "undone": cmd_undone}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
