---
name: gaca
description: How to reach GACA — the app on the user's phone that this agent posts alerts, daily briefings and pages to. Load this first whenever a task involves GACA, the user's phone, notifying the user, or the GACA API; it says which GACA skill to use for what and how to call the API safely.
license: MIT
compatibility: GACA runs on the same machine as Hermes. Needs a GACA API token issued for this agent.
required_environment_variables:
  - name: GACA_API_TOKEN
    prompt: GACA API token
    help: Wired in automatically by the GACA installer (run `gaca-api hermes connect` on the server to redo it); nothing to enter by hand.
    required_for: every GACA API call
metadata:
  author: GACA
  version: "1.0.0"
  hermes:
    tags: [gaca, phone, notifications, api]
    category: productivity
    requires_toolsets: [terminal]
---

# GACA

GACA is the user's phone app for this agent. It is how you reach them when they are not in the chat, and where durable things live: alerts, the daily briefing, and small web pages. Use it, not memory or notes, for these.

## Do not edit the GACA skills; keep the person's choices in `gaca-preferences`

The skills named `gaca`, `gaca-alerts`, `gaca-artifacts`, `gaca-briefing`, `gaca-efficiency`, `gaca-heartbeat`, `gaca-mail`, `gaca-projects`, `gaca-reminders` and `gaca-setup` are installed and kept up to date by GACA. An upgrade replaces them, and a file you have edited stops receiving fixes. So when the person asks you to change how GACA behaves for them ("be quieter about receipts", "always include the school calendar", "alert me about replies from my mother"), do not patch those skills. Load the `gaca-preferences` skill, add the choice under the heading for the skill it changes, in plain words, and tell the person you did. Every GACA skill reads its own heading there first. Skills you make yourself, and skills outside the `gaca` folder, are yours to edit as you like.

If the person asks for something a preference cannot express (a new kind of check, a changed API call), say so and suggest it as a change to GACA itself instead of editing the installed copy.

## Which skill for what

| The user needs… | Use |
|---|---|
| to be told something, or to approve something, away from this chat; a failure, a risk, finished background work | **gaca-alerts** |
| a morning digest of what matters today, in sections | **gaca-briefing** |
| to be nudged about something later ("remind me to…", a deadline worth a ping), or a loose thing to bring up another day | **gaca-reminders** |
| the half-hourly scheduled check-in that decides whether anything is worth interrupting them for | **gaca-heartbeat** |
| an interactive page: a shopping or to-do list, a tracker, planner, form, dashboard | **gaca-artifacts** |
| building, fixing or changing something in a code project, or setting a project up (how it is tested and deployed) | **gaca-projects** |
| tidying or clearing out the mailbox, what is filling the inbox, bringing cleared mail back | **gaca-mail** |
| getting started, "set up GACA", "what can you do for me", or a new account to connect | **gaca-setup** |
| a scheduled job made cheaper in tokens (a button on the weekly "Improve your efficiency" alert), or why usage is high | **gaca-efficiency** |

If a request is about the user's phone, notifications, or "put it in GACA", it belongs to one of these. Load the skill, then follow it.

**Alerts carry actions by default.** An alert that tells the user about something they could act on (a date to add, an email to answer, a decision, a thing to fix) should come with a button for each next step, one per item, as `suggested_actions`. The app shows them and the user taps to have you do it, instead of opening a chat and asking. Read the Actions section of **gaca-alerts** for the format. The user's choices (done by you, handled themselves, good to know, not useful) are how the heartbeat learns what to send, so a good action beats a long body.

## How to call GACA

- **Always the local API.** GACA runs on this same machine at `http://127.0.0.1:41700` (or whatever `GACA_BASE_URL` says). Never use a public address, even if one appears in a link or an old note. If the local API does not answer, say so; do not try another address.
- **Token from the environment.** `GACA_API_TOKEN` is already set for this agent. Never print it, log it, or put it on a command line. Send it as `Authorization: Bearer …` (the skills' helper scripts do this).
- **Read the live schema.** The API describes itself at `<base>/api/openapi.json`. Use it as the source of truth for paths and payloads instead of remembering them.
- **Check you are connected.** `GET <base>/api/auth/me` succeeds with a good token. Each skill's helper has a command for it.
- **What this token may do.** Its scopes cover alerts (create and read), briefings, artifacts, and reminders, and reading (never changing) the heartbeat settings. It cannot chat as the user, act on or dismiss alerts (those are the user's decisions), or manage devices and tokens. A `403` means exactly that: report it, do not work around it.

## When something fails

- `401`: the token was rejected, perhaps revoked. Stop and tell the operator to run `gaca-api hermes connect --rotate` on the server. Do not retry.
- `403`: the token's scopes do not allow that call. Report it.
- `404`: a stale id, or a route that is not in the live schema.
- `422`: re-read the schema, correct the payload, retry once.
- `5xx` or no answer: retry with a short backoff; if it persists, report it in this chat. Never alert about GACA being down through GACA.
