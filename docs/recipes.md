# What you can ask your agent to do

Each of these is a skill GACA gives your Hermes agent (see the [skills table](../README.md#hermes)). They are
starting points, not tutorials: tell your agent in plain words, and it reads the skill. Everything here only
*suggests*; your agent never sends, pays, merges or permanently deletes anything for you.

## Get set up in one conversation

Say "set me up" in a chat. The `gaca-setup` skill looks at what your agent can already reach (any mail,
any calendar), asks at most five questions, and writes your answers where GACA keeps your preferences.

## Keep your inbox clear

"Clean up my inbox." The `gaca-mail` skill moves clutter to **Trash only**, after a dry run you approve. It never
touches starred, important, unanswered or recent unread mail, mail from people who matter, or anything about
security, money, orders or appointments. Every run is logged, so "undo that" works. It needs a mail account that
allows moving mail (for Gmail, the `gmail.modify` permission); without it, nothing is touched.

## Be asked "are you ready?", once

The heartbeat reads your next few days of calendar and asks about the one event that needs something from you
(a flight, a first meeting, an open RSVP), after doing the legwork. Each next step is a button. It asks about an
event once, never twice.

## Look after a codebase

Ask your agent to "set up this repo as a codebase". It drafts a small `.gaca/codebase.toml` in the repo (how to test,
where production lives, how a deploy happens, the numbers you care about). From then on changes go through pull
requests with tests in GitHub Actions, and a daily check watches production, tests, stuck pull requests and
your numbers. A quiet morning costs nothing; a real problem arrives with its likely cause and a button to open a
fix. It never merges or deploys on its own.

## Use the phone less

Nothing to ask for: it is on by default. Alerts wait out your quiet hours (22:00 to 07:00) and stop buzzing after
six a day; what waited overnight arrives as one push in the morning; around 18:00 a quiet note says what came in,
who handled it and whether anything still waits on you; on Sunday it becomes a look back at the week. Only urgent
alerts and reminders always buzz. Change any of it in the app's heartbeat settings.

## Keep pages from piling up

Ask for a page ("a Costco list", "a trip planner") and your agent publishes it to the Artifacts tab. Pages nobody has
opened or changed for 45 days are put away (archived, never deleted) and the end-of-day note says which, with a
button to bring each back.

## Spend fewer tokens

Once a week GACA reads how many model tokens each scheduled job used and posts one alert with a button per
suggestion, usually "add a pre-run check": a small script that looks first and skips the model when nothing
changed. See [efficiency](efficiency.md) for the numbers and the rules.
