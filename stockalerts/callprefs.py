"""What one person chose for their calls. Saved with their account as user_data.call_prefs.

Keys: name (text), voice (one of call_voices in config.yaml), and openings, analysts and questions (true or false).
Also speed (normal or slow). Openings and analysts shape the daily report call; the rest apply to every call.
"""
import re
from dataclasses import dataclass

from .config import env


@dataclass
class CallPrefs:
    name: str = ""              # said at the start of every call
    voice: str | None = None    # None uses alerts.call_voice
    openings: bool = True       # act out a cheer or an alarm on big days
    analysts: bool = True       # say what analysts changed
    questions: bool = True      # end with "Any questions?"
    speed: str | None = None    # "normal" or "slow"; None uses alerts.call_speed. A request on a call beats it (callspeed.py)

    def greet(self, spoken: str) -> str:
        """'quick stock alert.' -> 'Hey Sam, quick stock alert.' A voice direction like [say loudly] stays in front."""
        tag, words = re.match(r"((?:\[[^\]]*\] ?)?)(.*)", spoken, re.S).groups()
        return f"{tag}Hey{' ' + self.name if self.name else ''}, {words}"


def clean_name(value) -> str:
    """People type this themselves and it is read aloud, so keep only what a name needs.
    Square brackets matter most: Bland reads them as voice directions."""
    name = re.sub(r"[^\w' -]|[\d_]", "", value if isinstance(value, str) else "")
    return " ".join(name.split())[:30].strip()


def read(saved: dict | None, voices=()) -> CallPrefs:
    """Preferences from a saved account row. A missing or bad value falls back to the default."""
    saved = saved if isinstance(saved, dict) else {}
    voice = str(saved.get("voice") or "").lower()
    flags = {k: saved[k] for k in ("openings", "analysts", "questions") if isinstance(saved.get(k), bool)}
    return CallPrefs(clean_name(saved.get("name")), voice if voice in {str(v).lower() for v in voices} else None,
                     speed=saved["speed"] if saved.get("speed") in ("normal", "slow") else None, **flags)


def owner() -> CallPrefs:
    """The app owner's own calls, set by the CALL_NAME secret and config.yaml."""
    return CallPrefs(clean_name(env("CALL_NAME")))
