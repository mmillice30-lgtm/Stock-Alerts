"""Notifications sent straight from the app to each person's phone or computer (web push).

People tap "Turn on notifications" in the app and nothing else: no extra app and no other site.
Their browser gives the app a subscription, saved with their account in user_data.push_subs.

Web push needs one key pair for the whole app. ensure_keys() makes it on the first run with the
Supabase secrets and keeps it in Supabase, so nobody has to create or paste it. The private half is
in push_private, which only the secret key can read. The app reads the public half from push_public.
"""
import base64
import json
import logging
from urllib.parse import urlparse

import requests

from .config import env
from .userprices import _headers, configured

log = logging.getLogger(__name__)

APP_URL = "https://mmillice30-lgtm.github.io"      # tells push services whose app this is; must have no path
KEEP_HOURS = 6      # a phone that is off gets the notification if it comes back within this time
# People save their own subscriptions, so only ever post to the browsers' real push services.
HOSTS = ("fcm.googleapis.com", "updates.push.services.mozilla.com")
HOST_ENDINGS = (".push.apple.com", ".notify.windows.com", ".push.services.mozilla.com")

_private_key = None


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def new_private_key() -> str:
    from cryptography.hazmat.primitives.asymmetric import ec
    return _b64(ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value.to_bytes(32, "big"))


def public_key(private: str) -> str:
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    raw = base64.urlsafe_b64decode(private + "=" * (-len(private) % 4))
    key = ec.derive_private_key(int.from_bytes(raw, "big"), ec.SECP256R1())
    return _b64(key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint))


def _rest(method: str, table: str, prefer: str = "", **kw):
    url, key = env("SUPABASE_URL").rstrip("/"), env("SUPABASE_SERVICE_KEY")
    headers = _headers(key) | ({"Prefer": prefer} if prefer else {})
    r = requests.request(method, f"{url}/rest/v1/{table}", headers=headers, timeout=30, **kw)
    r.raise_for_status()
    return r.json() if r.content else None


def ensure_keys() -> str:
    """The private key. Made once: if two runs race, the first one saved wins and both use it."""
    global _private_key
    if _private_key:
        return _private_key
    rows = _rest("GET", "push_private", params={"select": "private_key", "id": "eq.1"})
    if not rows:
        _rest("POST", "push_private", "resolution=ignore-duplicates", json={"id": 1, "private_key": new_private_key()})
        rows = _rest("GET", "push_private", params={"select": "private_key", "id": "eq.1"})
    private = rows[0]["private_key"]
    _rest("POST", "push_public", "resolution=merge-duplicates", json={"id": 1, "public_key": public_key(private)})
    _private_key = private
    return private


def prepare() -> None:
    """Make the keys as soon as Supabase is connected, so the app's button works before the first alert."""
    if configured():
        ensure_keys()


def allowed(endpoint) -> bool:
    try:
        u = urlparse(endpoint)
        host, port = u.hostname or "", u.port
    except (TypeError, ValueError, AttributeError):
        return False
    return u.scheme == "https" and port in (None, 443) and (host in HOSTS or host.endswith(HOST_ENDINGS))


def subscriptions(row: dict) -> list[dict]:
    subs = row.get("push_subs")
    return [s for s in subs if isinstance(s, dict) and allowed(s.get("endpoint")) and isinstance(s.get("keys"), dict)][:5] \
        if isinstance(subs, list) else []


def _post(sub: dict, payload: str, private: str) -> int:
    """HTTP status from the push service."""
    from pywebpush import WebPushException, webpush
    try:
        r = webpush({"endpoint": sub["endpoint"], "keys": sub["keys"]}, payload, vapid_private_key=private,
                    vapid_claims={"sub": APP_URL}, ttl=KEEP_HOURS * 3600, headers={"Urgency": "high"}, timeout=30)
        return r.status_code
    except WebPushException as e:
        if e.response is None:
            raise
        return e.response.status_code


def forget(user_id: str, endpoints: set) -> None:
    """Drop devices that turned notifications off. Reads the list again, in case a device was just added."""
    rows = _rest("GET", "user_data", params={"select": "push_subs", "user_id": f"eq.{user_id}"})
    subs = [s for s in (rows[0].get("push_subs") if rows else None) or [] if s.get("endpoint") not in endpoints]
    _rest("PATCH", "user_data", params={"user_id": f"eq.{user_id}"}, json={"push_subs": subs})


def send(row: dict, title: str, body: str, ticker: str = "") -> int:
    """Notify every device one person turned on. Raises if none of them could be reached."""
    private = ensure_keys()
    payload = json.dumps({"title": title[:120], "body": body[:1500], "tag": f"{ticker}:{title}"[:120]})
    reached, gone = 0, set()
    for sub in subscriptions(row):
        try:
            status = _post(sub, payload, private)
        except Exception as e:      # one bad device must not stop the person's others
            log.warning("a device could not be notified: %s", type(e).__name__)
            continue
        if status in (404, 410):
            gone.add(sub["endpoint"])
        elif status < 300:
            reached += 1
        else:
            log.warning("push service answered %s", status)
    if gone:
        try:
            forget(row["user_id"], gone)
        except Exception as e:
            log.warning("could not remove an old device: %s", e)
    if not reached:
        raise RuntimeError("no device could be notified")
    return reached
