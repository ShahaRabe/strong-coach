# Strong Coach

Keeps your Strong (strong.app) workout history and asks your Home Assistant
Claude conversation agent to plan the next workout. The result is a CSV that
Strong can import (Settings > Import CSV).

## Getting workouts in

* **Full history:** in Strong, Settings > Export data, then upload the CSV on
  the Strong Coach page. Uploading again is safe: workouts are matched by their
  start time and replaced, not duplicated.
* **One workout:** open it in Strong, share it as text and pick
  **Home Assistant** in Android's share menu. Any text shared to Home Assistant is read as a workout; the add-on shows
  a notification in Home Assistant.

## Planning

Pick **Home**, **Work** or **Away** first. Work means a fully equipped gym; Home limits Claude to the
equipment you list under **Home gym equipment** (one item per line); Away is bodyweight only, with no
equipment at all. Your choice is remembered.

Claude first reviews every exercise in your history (trend and a takeaway for each), then plans. Optionally type what you want ("legs, 45 minutes", "lighter day"), press
**Plan next workout**, check the plan, then **Download CSV** and import it in
Strong. The workout is dated today, so it shows up as today's session; start
it again from your history to do it.

## Options

* `agent_id`: the conversation agent entity to use, e.g. `conversation.claude`.
  Find it under Settings > Voice assistants, or Developer tools > States.
* `timezone`: used for dates of shared workouts and planned workouts.
* `history_workouts`: how many recent workouts to send to Claude in full; 0 (default) sends all. The per-exercise summary always covers your whole history.

If plans come back cut off, raise the maximum tokens in the Claude
integration's options.
