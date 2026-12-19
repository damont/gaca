---
name: gaca-setup
description: Get GACA working well for one person in a few minutes, by checking what you can already reach (mail, calendar, web, code tools) and asking a handful of short questions. Use when the person says "set up GACA", "get me started" or "what can you do for me", when they have just connected GACA and nothing is configured yet, or to re-run it later after connecting a new account. Works with any mail or calendar provider.
license: MIT
compatibility: Needs the GACA skills and the person's GACA token. Uses only the tools the agent already has.
required_environment_variables:
  - name: GACA_API_TOKEN
    prompt: GACA API token
    help: Wired in automatically by the GACA installer (run `gaca-api hermes connect` on the server to redo it); nothing to enter by hand.
    required_for: recording what the person is happy with (known activity, people who matter)
metadata:
  author: GACA
  version: "1.0.0"
  hermes:
    tags: [setup, onboarding, gaca, preferences]
    category: productivity
    requires_toolsets: [terminal]
---

# Setting GACA up for someone

> GACA keeps this skill up to date, so do not edit it. If the person's answers need recording, put them in the `gaca-preferences` skill under the heading `gaca-setup` (and under each other skill's heading, as below).

The goal is a short, friendly conversation, not a form. Five minutes, a few questions, and then GACA is useful and quiet. Nothing here is tied to one mail or calendar provider: use whatever tools you have.

## 1. Look before you ask

Never ask what you can find out. Check your own tools and say, in a few lines:

- **Mail**: can you read it, and which account? (Whatever you have: Gmail, Outlook, IMAP, none.) Can you send or delete? Say plainly what you can only read.
- **Calendar**: can you see it, and which calendars?
- **Web search**: can you look things up?
- **Code**: are `git` and `gh` there, and is `gh` signed in?
- **Phone**: is the GACA app paired? (`gaca-api doctor` on the server lists all of this; the person can run it, you cannot need it.)

For anything missing, say what it would unlock in one sentence and offer to help connect it, then carry on without it. Never pretend to have a source you do not have.

## 2. Ask, one question at a time

Skip any question the person has already answered in `gaca-preferences` or that does not apply to what you can reach. Offer a sensible default for each so "sure" is a complete answer. Stop whenever they want to.

1. **What do you want looked after?** Mail, calendar, a coding project, a daily briefing, small tools. Only set up what they pick.
2. **How loud should I be?** Default: alert only for things that need them (a reply someone is waiting on, something due soon, something that looks wrong), never to say "all fine", at most a few a day. Ask for quiet hours if they have them.
3. **Who and what is normal?** If you can see mail: offer "anything here I should always leave alone?" (receipts, their own trades, a school list). Add each with `heartbeat.py known-activity add ...`. Do not ask who matters most: you learn that yourself from who they write to and reply to (see the heartbeat skill, "Learning who matters"). If the list is empty and you can see sent mail, do that first look now.
4. **A morning briefing?** If yes: what time, which sections (calendar, weather and where, news topics, sports, tasks). Use the `gaca-briefing` skill to set the job; weather needs their location.
5. **Anything you should never do?** Delete mail, send anything without asking, touch a particular account or calendar. Record it as a plain rule.

## 3. Write down what they said

- Choices about how a GACA skill behaves go in `gaca-preferences`, under that skill's heading, in plain words ("heartbeat: quiet between 22:00 and 07:00", "briefing: weather for Raleigh, news: space and local").
- Facts about their world go to GACA itself: normal activity via `heartbeat.py known-activity add`, people via `heartbeat.py people add` (only with a reason you can name).
- Under the heading `gaca-setup`, record the date, which sources you had, and what you offered but they declined, so a later run does not ask again.

## 4. Finish small

Say in a few lines what is now on and what is not, and the one thing worth trying next ("ask me to summarize today's mail"). Do not read the person a tutorial. Re-running this skill later should only ask about what changed: a new account, a new project, or something they said they wanted louder or quieter.
