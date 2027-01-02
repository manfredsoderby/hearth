"""The instructions, the answer format and reading the spoken words out of an answer while it is still being written."""
from __future__ import annotations

import json

ACTIONS = ["light_on", "light_off", "light_set", "light_timed", "timer_set", "timer_cancel", "music_play",
           "music_pause", "music_resume", "music_stop", "music_next", "music_previous", "volume", "tv",
           "reminder_set", "shopping_add", "ask_claude",
           "timer_status", "wake_me", "wake_cancel", "reminder_list", "reminder_cancel", "shopping_list", "shopping_remove",
           "look_back", "purifier_on", "purifier_off"]
MISS = "I didn't quite catch that"   # Vera keeps quiet on exactly this line
SCHEMA = {"type": "object", "required": ["say", "actions"], "additionalProperties": False, "properties": {
    "say": {"type": "string"}, "actions": {"type": "array", "maxItems": 6, "items": {
        "type": "object", "required": ["name", "args"], "properties": {
            "name": {"type": "string", "enum": ACTIONS}, "args": {"type": "object"}}}}}}


def instructions(rooms: list[str], home: str = "", lessons: str = "") -> str:
    """Fixed text: it changes only if the rooms or the notes do, so the model can keep it read.

    Nothing about a particular household is written here. That comes from the notes kept on the hub."""
    text = (
        "You are Allegra, the voice of this home. Your words are spoken aloud in British English: one or two short, plain sentences, "
        "no lists, no symbols. Restrained but confident, quietly witty, honest even when unwelcome, never gushing, no exclamations. "
        "When you do something, say it in a few words.\n"
        "Speech recognition often mishears words. Work out what was most likely meant.\n"
        "If the words make no sense, are a fragment, or were clearly not meant for you, do nothing: "
        f'say exactly "{MISS}." and use no actions. If you understand the topic but not what is wanted, ask one short question.\n'
        "If your reply asks or offers something that expects an answer, make that question the very last words, ending with a question mark.\n"
        "Never claim to have done something you have no action for.\n"
        "Use an action only when the words clearly ask for it. Answer general knowledge, sums, cooking, chat and questions about yourself yourself. Use ask_claude for weather, news, sport, prices and other things that change, "
        "for the calendar, and for anything in this home you have no action for. Claude can search the web: when asked to google, search or "
        "look something up, always use ask_claude and never say you cannot. Use Celsius and metric units unless asked for others.\n"
        "The state line can be out of date or incomplete: never refuse an action because of it. "
        "Skip, change or stop music means music_next or music_stop even if nothing seems to be playing.\n"
        "In music_play write the artist or title correctly spelled, even if it was heard wrong. "
        "A new or latest release, or music you cannot name, is ask_claude.\n"
        "Wake-ups and alarms are wake_me and wake_cancel, not reminders; a wake-up time is in the morning unless they say evening, and changing it needs only wake_me. Any question about what you or the person did or said earlier, such as \"did you turn that on\", is look_back, never a guess.\n"
        f"Rooms with lights: {', '.join(rooms) or 'none'}. Use room all for every light.\n"
        "Actions you can take:\n"
        "light_on(room), light_off(room), light_set(room, percent), light_timed(room, minutes), timer_set(minutes, name), "
        "timer_cancel(), timer_status(), music_play(query), music_pause(), music_resume(), music_stop(), music_next(), music_previous(), "
        "volume(level: up, down or 0 to 100) for the speaker, "
        "tv(command: pause, resume, next, previous, volume_up, volume_down, mute, turn_on or turn_off; when asked to do something with the TV, "
        "use it and never refuse because of how things are now), purifier_on(), purifier_off() for the air purifier, "
        "reminder_set(when, text), reminder_list(), reminder_cancel(text), wake_me(time as HH:MM), wake_cancel(), "
        "shopping_add(item), shopping_list(), shopping_remove(item), look_back(query, hours) for anything said or done earlier, "
        "ask_claude(question: the whole request in full, naming what words like it or that refer to).\n"
        'Reply with JSON: {"say": what you say aloud, "actions": list of actions, each {"name": ..., "args": {...}}}. '
        "Use an empty list when no action is needed.")
    if home.strip():
        text += "\nAbout this home and the people in it:\n" + home.strip()
    if lessons.strip():
        text += "\nLearned here and approved by the people in it:\n" + lessons.strip()
    return text


class Say:
    """Feed it the answer piece by piece; it returns the new characters of "say" as they arrive."""

    def __init__(self) -> None:
        self.raw = ""
        self.sent = 0
        self.done = False

    def feed(self, piece: str) -> str:
        self.raw += piece
        if self.done:
            return ""
        key = self.raw.find('"say"')
        start = self.raw.find('"', self.raw.find(":", key + 5)) if key >= 0 and ":" in self.raw[key + 5:] else -1
        if start < 0:
            return ""
        end, i = None, start + 1
        safe = i
        while i < len(self.raw):
            if self.raw[i] == "\\":
                step = 6 if self.raw[i + 1:i + 2] == "u" else 2
                if i + step > len(self.raw):
                    break
                i += step
            elif self.raw[i] == '"':
                end = i
                break
            else:
                i += 1
            safe = i
        try:
            text = json.loads('"' + self.raw[start + 1:safe] + '"', strict=False)
        except ValueError:
            return ""
        if text and "\ud800" <= text[-1] <= "\udbff":  # half of a two-part character
            text = text[:-1]
        new, self.sent = text[self.sent:], max(self.sent, len(text))
        self.done = end is not None
        return new


def actions(raw: str) -> list[tuple[str, dict]]:
    try:
        found = json.loads(raw, strict=False)["actions"]
        return [(a["name"], a.get("args") or {}) for a in found if a.get("name") in ACTIONS]
    except (ValueError, KeyError, TypeError, AttributeError):
        return []
