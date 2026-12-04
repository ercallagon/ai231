"""The owner's local profile: configured identity, background and preferences.

It is a private file the owner writes, separate from conversation turns and task memory, and it is not
authentication of whoever is speaking. Only the named fields are read. It answers identity questions locally
and is attached to a personal-website task; it is not sent with other model requests.
"""

import json
import os
from pathlib import Path
import re

DEFAULT = Path.home() / "ai231" / "me4-voice-document-agent" / "var" / "config" / "profile.json"
TEXT_FIELDS = {"display_name": 80, "current_role": 120, "background": 600, "site_preferences": 300}
MAX_PREFERENCES, MAX_PREFERENCE = 8, 120
IDENTITY = re.compile(
    r"\W*(?:hey swift\W+)?(?:who am i|what(?:'s| is) my name|what do i do|"
    r"what(?:'s| is) my (?:current )?(?:role|job|background)|what are my preferences|"
    r"what do you know about me)\W*", re.I)
_OWN = r"(?:web ?site|web ?page|home ?page|portfolio)"
PERSONAL_SITE = re.compile(
    r"\b(?:build|make|create|generate|design)\b[^.!?]{0,40}?(?:"
    rf"\bmy (?:own )?(?:(?:personal|professional) )?{_OWN}\b(?!\s+(?:about|for) (?!me\b|myself\b))"
    rf"|\bme (?:a |an )?(?:(?:personal|professional) {_OWN}|portfolio)\b"
    rf"|\b(?:a |an )?(?:personal|professional) {_OWN} for me\b"
    rf"|\b{_OWN} about (?:me|myself)\b)", re.I)


def path():
    return Path(os.environ.get("ME4_PROFILE", "").strip() or DEFAULT)


def load():
    """The configured fields, or {} when there is no usable private profile."""
    file = path()
    try:
        if file.is_symlink() or file.stat().st_mode & 0o077 or file.stat().st_size > 16_000:
            return {}
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}

    def clean(value, limit):
        return " ".join(value.split())[:limit] if isinstance(value, str) else ""

    out = {name: text for name, limit in TEXT_FIELDS.items() if (text := clean(data.get(name), limit))}
    listed = data.get("preferences")
    if isinstance(listed, list):
        if kept := [text for item in listed[:MAX_PREFERENCES] if (text := clean(item, MAX_PREFERENCE))]:
            out["preferences"] = kept
    return out if out.get("display_name") else {}


def describe(profile):
    lines = [f"Name: {profile['display_name']}."]
    for name, label in (("current_role", "Current role"), ("background", "Background"),
                        ("site_preferences", "Website preferences")):
        if profile.get(name):
            lines.append(f"{label}: {profile[name].rstrip('.')}.")
    if profile.get("preferences"):
        lines.append(f"Preferences: {'; '.join(profile['preferences'])}.")
    return " ".join(lines)


def identity_answer(question):
    """A local answer to a question about the owner's own profile, else None. No model or network is used."""
    if IDENTITY.fullmatch(question) and (profile := load()):
        return f"From this Swift's configured profile. {describe(profile)}"
    return None


def site_goal(goal, instruction, limit):
    """The build goal with the owner's configured facts, for a request for the owner's own website."""
    if not PERSONAL_SITE.search(instruction) or not (profile := load()):
        return goal
    facts = ("\nOwner profile (configured by the owner; the only source of facts about them): "
             f"{describe(profile)} Do not invent employers, dates, contact details, projects or links; "
             "omit sections the profile does not support.")
    # The closing period ends the task's title before the profile text.
    return goal[:max(limit - len(facts) - 1, 0)].rstrip(" .") + "." + facts
