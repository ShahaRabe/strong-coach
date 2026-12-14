# Strong Coach for Home Assistant

A Home Assistant app (add-on) that keeps your [Strong](https://www.strong.app/) workout
history and asks your Home Assistant AI conversation agent (built for Claude) to review every
exercise and plan your next workout. The plan comes out as a CSV that Strong imports
(Settings → Import CSV).

## Features

- Upload your full Strong export, or share single workouts from Strong to Home Assistant
  with Android's share menu.
- Per-exercise review: trend, estimated one-rep max over time and a takeaway for each exercise.
- Plans for a fully equipped gym (Work), your own equipment list (Home), or bodyweight only with no equipment (Away).
- One-tap download of the plan, then Strong opens so you can import it.

## Requirements

- Home Assistant OS or Supervised (apps/add-ons support).
- A conversation agent, e.g. the Anthropic (Claude) integration.
- Optional: the Home Assistant Android app, for sharing workouts from Strong.

## Install

[![Add repository](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FShahaRabe%2Fstrong-coach)

Or: Settings → Apps → Install app → ⋮ → Repositories, add
`https://github.com/ShahaRabe/strong-coach`, then install **Strong Coach**.

Then set `agent_id` on the Configuration tab (find it in Developer tools → States, it starts
with `conversation.`), start the app and turn on **Show in sidebar**. See
[the app's documentation](strong_coach/DOCS.md) for details.

## Notes

Not affiliated with Strong. Your workout data stays in your Home Assistant; it is only sent to
the conversation agent you configure when you ask for a plan.
