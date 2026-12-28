"""Writes voice.yaml, the automation that hands calendar sentences to the app. Run: python voice.py Alex Sam
Put the result in with Settings > Automations > Create > Edit in YAML, or through the config API. Delete to undo."""
import json
import sys

PRE = "[(can|could|would|will) you] [please] "
CAL = "[the|my|our] [shared] calendar"


def sentences(people):
    names = "(" + "|".join(p.lower() for p in people) + ")"
    whose = f"[the|my|our|{'|'.join(p.lower() + chr(39) + 's' for p in people)}|{'|'.join(p.lower() + 's' for p in people)}] [shared] calendar"
    free = "(free|busy|available|doing anything)"
    out = [
        # add: the word "calendar" is required, so the shopping list, reminders and alarms are never caught
        PRE + "(add|put|enter|save|create|schedule) {what} calendar",
        PRE + "(add|put|enter|save|create|schedule) {what} calendar {rest}",
        PRE + "(add|put|enter|save|create|schedule) [a] [new] (calendar (event|entry)) {what}",
        "(in|on) " + CAL + " (add|put|enter|save) {what}",
        # ask
        f"(what is|what's) (on|in) {whose}",
        f"(what is|what's) (on|in) {whose} {{when}}",
        f"(what is|what's) next (on|in) {whose}",
        "(what is|what's) on {when} (on|in) " + CAL,
        "what do (I|we) have planned [{when}]",
        f"what does {names} have planned [{{when}}]",
        f"(what are|what's|what is) (my|our|{names}'s) (plans|schedule) [{{when}}]",
        "do (I|we) have (anything|something) (planned|booked) [{when}]",
        f"(am I|are we|is {names}) [both] {free}",
        f"(am I|are we|is {names}) [both] {free} {{when}}",
        f"when (is|are|am|do|does) {{what}} (on|in) {CAL}",
        # remove, always with a question back first
        PRE + f"(remove|delete|cancel|take) {{what}} (from|off) {whose}",
        PRE + f"(remove|delete|cancel|take) {{what}} (from|off) {whose} {{rest}}",
        "yes [please] (remove|delete) (it|that)",
    ]
    return out


def automation(people):
    return {
        "id": "allegra_calendar_voice",
        "alias": "Allegra: calendar by voice",
        "description": "Hands a calendar sentence to the Calendar app and speaks its answer. Rollback: delete.",
        "mode": "queued",
        "triggers": [{"trigger": "conversation", "command": sentences(people)}],
        "actions": [
            {"variables": {"request": "r{{ now().timestamp() }}"}},
            {"event": "allegra_calendar", "event_data": {"id": "{{ request }}", "text": "{{ trigger.sentence }}"}},
            {"wait_template": "{{ states('sensor.allegra_calendar') == request }}", "timeout": "00:00:05",
             "continue_on_timeout": True},
            {"set_conversation_response":
                "{{ state_attr('sensor.allegra_calendar', 'speech') if states('sensor.allegra_calendar') == request "
                "else 'The calendar did not answer.' }}"},
        ],
    }


if __name__ == "__main__":
    print(json.dumps(automation(sys.argv[1:] or ["Alex", "Sam"]), indent=2))   # JSON is valid YAML
