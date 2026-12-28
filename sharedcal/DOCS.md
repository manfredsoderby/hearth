# Calendar

The home's shared calendar, by voice and on the phones. Events live in Home Assistant's own local calendars, so the
Home Assistant app on each phone shows them under **Calendar** (add, edit, repeat and delete by tapping). This app
adds the voice part. It stays on the hub and nothing is sent to Claude to answer.

## What to say

| To | Say |
|---|---|
| Add | "Add dentist to the calendar on Friday at 3" · "Put a trip in the calendar from Friday to Sunday" |
| Add to one person | "Add gym to my calendar every Monday from 6 to 7 pm" · "... to Sam's calendar" |
| Repeat | "every week / other Tuesday / weekday / month / year", "on the first of every month" (birthdays repeat yearly) |
| Important | "Add important tax meeting ..." |
| Ask | "What's on the calendar tomorrow / next week?" · "What do we have planned this weekend?" · "What is next on the calendar?" |
| Free or busy | "Am I free on Friday at 3?" · "Is Sam free tomorrow?" · "Are we both free on Saturday?" |
| Find | "When is the dentist on the calendar?" |
| Remove | "Remove the dentist from the calendar", then "Yes, remove it". "Remove that from the calendar" removes the last one added. |

Adding needs the word **calendar**, so the shopping list, reminders and alarms are left alone. Every add is read
back with its day, date and time: listen for mishearing. A time like "at 3" means the afternoon (1 to 7), "at 9"
the morning. "Next Friday" means the first Friday after today. With no calendar named, events go to the shared one.
"My calendar" uses Voice ID.

Changing an event is done on the phone.

A calendar entry is information only. It never means that nobody is home, and nothing is switched by it.

## Set up
1. Make one local calendar per person and one shared (Settings > Devices & services > Add > Local calendar).
2. Set the app's `people` (`Name=calendar.entity`, comma separated) and `shared` options; start it.
3. `python voice.py Name1 Name2` prints the automation; add it (Settings > Automations > Create > Edit in YAML).
4. Settings > Voice assistants > Expose: leave the calendars **not** exposed, and tell the Claude prompt:
   "Calendar: you cannot read or change the calendar yourself. To add, the person says 'add ... to the calendar';
   to ask, 'what is on the calendar'. Never claim you added something."

Like other commands handled on the hub, a calendar sentence and its answer can appear in the Journal's last lines,
which Claude sees on a later question.

## Undo
Delete the automation "Allegra: calendar by voice", stop and uninstall the app, delete the prompt sentence. The
calendars and their events stay until you delete them too.
