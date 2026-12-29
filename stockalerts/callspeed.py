"""How fast calls are read out: "normal" or "slow". People can also ask for it on a call, and it sticks.

Bland has no speed setting, so slow means more pauses, shorter sentences and an instruction to the voice.

Nothing is stored here. Every call carries, as Bland metadata, the speed it used, the saved setting at that time,
and `speed_read`: the newest call whose transcript was already checked for a request. The next call reads the
transcripts since then. Changing the saved setting beats an older request made on a call.
"""
import logging
import re
from datetime import datetime, timedelta, timezone

from . import notify

log = logging.getLogger(__name__)
SPEEDS = ("normal", "slow")
LOOK_BACK = timedelta(days=60)
SETTLE = timedelta(seconds=30)      # Bland is still filling in a call that just ended
GIVE_UP = timedelta(hours=2)        # a call that never finishes is not waited for

SLOWLY = ("Speak slowly on this call: very short sentences, one number per sentence, and write \" … \" between "
          "sentences and after commas, which makes you pause. ")
OFFER = (
    "If they ask you to slow down, say exactly: \"Okay, I'll talk slower from now on.\" From then on use very short "
    "sentences with \" … \" between them. If you had not finished reading, start again from the beginning, slowly; "
    "if you had, offer to repeat the main points slowly. "
    "If they ask you to speed up or go back to normal, say exactly: \"Okay, I'll talk at normal speed from now on.\" "
    "Their next calls will remember it. "
)

PROMISE = re.compile(r"\bi(?:'ll| will) [^.?!…]*\bfrom now on\b", re.I)
NOT = re.compile(r"\b(?:don't|dont|do not|didn't|no need to|never)\b[^.?!]{0,20}\b(?:slow|speed|fast)", re.I)
# Worded so that "will sales slow down?" or "is it growing too fast?" is not taken as a request
ASKS = [
    ("slow", re.compile(
        r"(?:^|[.?!,] *|\b(?:you|you to|please|just|hey) )slow (?:(?:it|that|this|things) )?down\b"
        r"|\b(?:talk|speak|read|say)(?:ing)? (?:\w+ ){0,3}?slow(?:er|ly)?\b|\b(?:you|please) go (?:\w+ )?slow(?:er|ly)?\b"
        r"|\b(?:you're|you are|you were|that's|that is|that was) (?:\w+ ){0,3}?too fast\b", re.I)),
    ("normal", re.compile(
        r"(?:^|[.?!,] *|\b(?:you|you to|please|just|hey) )speed (?:(?:it|that|this|things) )?(?:back )?up\b"
        r"|\b(?:talk|speak|read|say)(?:ing)? (?:\w+ ){0,3}?fast(?:er)?\b|\b(?:you|please) go (?:\w+ )?faster\b"
        r"|\bnormal speed\b|\b(?:you're|you are|you were|that's|that is|that was) (?:\w+ ){0,3}?too slow\b", re.I)),
]


def clean(value) -> str | None:
    value = str(value or "").strip().lower()
    return value if value in SPEEDS else None


def asked(call: dict) -> str | None:
    """The speed the person last asked for on this call, if they did. `call` is Bland's call details."""
    for line in reversed(call.get("transcripts") or []):
        text = (line.get("text") or "").replace("’", "'").strip()
        if line.get("user") == "assistant":
            if m := PROMISE.search(text):
                if re.search(r"\bslow", m[0], re.I):
                    return "slow"
                if re.search(r"\bnormal\b|\bfaster\b", m[0], re.I):
                    return "normal"
        elif line.get("user") == "user" and not NOT.search(text):
            for speed, pattern in ASKS:
                if pattern.search(text):
                    return speed
    return None


def _time(value) -> datetime:
    t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _pending(call: dict, now: datetime) -> bool:
    """Is this call still to come, under way, or not fully recorded yet?"""
    start = _time(call.get("started_at") or call.get("start_time") or call["created_at"])
    if now - start > GIVE_UP:
        return False
    return not call.get("completed") or now - start < timedelta(minutes=float(call.get("call_length") or 0)) + SETTLE


def choose(setting: str, phone: str, now: datetime | None = None) -> tuple[str, dict]:
    """The speed for the next call to `phone`, and the metadata that call must carry so the one after it knows."""
    now = now or datetime.now(timezone.utc)
    try:
        calls = [c for c in notify.list_calls(now - LOOK_BACK, to=phone) if clean((c.get("metadata") or {}).get("speed"))]
    except Exception as e:      # never lose a call over this; without metadata the next call still finds the request
        log.warning("could not read earlier calls for the call speed: %s", type(e).__name__)
        return setting, {}
    calls.sort(key=lambda c: _time(c["created_at"]), reverse=True)
    if not calls:
        return setting, {"speed": setting, "speed_set": setting, "speed_read": ""}
    last = calls[0]["metadata"]
    if last.get("speed_set") != setting:        # the saved setting was changed since the last call
        return setting, {"speed": setting, "speed_set": setting, "speed_read": calls[0]["created_at"]}

    speed, found, read = last["speed"], False, last.get("speed_read") or ""
    done = calls[0]["created_at"]       # everything up to here has been read, unless a call below has to wait
    for i, call in enumerate(calls):
        if read and _time(call["created_at"]) <= _time(read):
            break
        older = calls[i + 1]["created_at"] if i + 1 < len(calls) else read
        if _pending(call, now):
            done = older
            continue
        if found or not call.get("call_length"):
            continue
        try:
            wish = asked(notify.get_call(call["call_id"]))
        except Exception as e:
            log.warning("could not read a call for the call speed: %s", type(e).__name__)
            done = older
            continue
        if wish:
            speed, found = wish, True
    return speed, {"speed": speed, "speed_set": setting, "speed_read": done}
