"""Writes voice.yaml's content, the automation that hands these sentences to the app. Run: python voice.py
Put it in through the config API or Settings > Automations > Edit in YAML. Delete the automation to undo."""
import json

PRE = "[(can|could|would|will) you] [please] "

SENTENCES = [
    PRE + "undo [that|it|this] [please]",
    PRE + "undo [the|my|your] last (thing|action|one|change|command|request) [you did] [please]",
    PRE + "undo what you [just] did [please]",
    PRE + "revert (that|it|this|the last change) [please]",
    PRE + "take (that|it) back [please]",
    "yes [please] undo [it|that] [please]",
    "[please] (stop|cancel) everything [please|now]",
    PRE + "(cancel|stop|delete|clear|remove) (all|every) [of] [the|my] timer[s] [please|now]",
    PRE + "(cancel|stop|delete|clear|remove) (the|my) timers [please|now]",
    "yes [please] cancel (them|those|it all|all of them|everything) [please]",
    "good",
    "good (answer|job|one)",
    "(that's|that is|that was) (good|right|correct|perfect) [answer]",
    "[no] wrong [answer]",
    "[no] (that's|that is|that was) (wrong|not right)",
    "[no] (that's|that is|that was) not what I (said|asked|meant)",
]


def automation():
    return {
        "id": "allegra_takeback_voice",
        "alias": "Allegra: undo, stop everything, good and wrong",
        "description": "Hands these sentences to the Take back app and speaks its answer. Rollback: delete.",
        "mode": "queued",
        "triggers": [{"trigger": "conversation", "command": SENTENCES}],
        "actions": [
            {"variables": {"request": "r{{ now().timestamp() }}"}},
            {"event": "allegra_takeback", "event_data": {"id": "{{ request }}", "text": "{{ trigger.sentence }}"}},
            {"wait_template": "{{ states('sensor.allegra_takeback') == request }}", "timeout": "00:00:08",
             "continue_on_timeout": True},
            {"set_conversation_response":
                "{{ state_attr('sensor.allegra_takeback', 'speech') if states('sensor.allegra_takeback') == request "
                "else 'That did not answer.' }}"},
        ],
    }


if __name__ == "__main__":
    print(json.dumps(automation(), indent=2))   # JSON is valid YAML
