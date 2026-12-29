import base64
import json

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from stockalerts import webpush


def b64(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


@pytest.fixture
def rest(monkeypatch):
    """A stand-in for the Supabase tables."""
    monkeypatch.setenv("SUPABASE_URL", "https://x.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", "sb_secret_x")
    monkeypatch.setattr(webpush, "_private_key", None)
    tables = {"push_private": [], "push_public": [], "user_data": []}

    def fake(method, table, prefer="", params=None, json=None):
        if method == "GET":
            return [dict(r) for r in tables[table]]
        if method == "PATCH":
            tables[table][0].update(json)
        elif not tables[table]:
            tables[table].append(json)
        elif "merge" in prefer:
            tables[table][0].update(json)
    monkeypatch.setattr(webpush, "_rest", fake)
    return tables


def sub(endpoint="https://fcm.googleapis.com/fcm/send/abc"):
    key = ec.generate_private_key(ec.SECP256R1())
    pub = key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    return key, {"endpoint": endpoint, "keys": {"p256dh": b64(pub), "auth": b64(b"0123456789abcdef")}}


def test_keys_are_made_once_and_only_the_public_half_is_shared(rest, monkeypatch):
    first = webpush.ensure_keys()
    monkeypatch.setattr(webpush, "_private_key", None)
    assert webpush.ensure_keys() == first
    public = rest["push_public"][0]
    assert first not in json.dumps(public)
    assert len(base64.urlsafe_b64decode(public["public_key"] + "=")) == 65


def test_nothing_happens_without_the_supabase_secrets(monkeypatch):
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_KEY", raising=False)
    monkeypatch.setattr(webpush, "_rest", lambda *a, **k: pytest.fail("called Supabase"))
    webpush.prepare()


def test_only_real_push_services_are_contacted():
    assert webpush.allowed("https://fcm.googleapis.com/fcm/send/x")
    assert webpush.allowed("https://web.push.apple.com/x")
    assert webpush.allowed("https://wns2-by3p.notify.windows.com/w/?token=x")
    for bad in ("http://fcm.googleapis.com/x", "https://169.254.169.254/x", "https://evil.com/fcm.googleapis.com",
                "https://web.push.apple.com.evil.com/x", "https://a@evil.com/x", "https://fcm.googleapis.com:bad/x", None, 5):
        assert not webpush.allowed(bad), bad


def test_the_device_can_read_the_notification(rest, monkeypatch):
    import http_ece
    device, s = sub()
    sent = {}

    class Answer:
        status_code, text, headers, reason = 201, "", {}, "Created"

    def post(self_or_url, *a, **k):
        sent.update(k)
        return Answer()
    monkeypatch.setattr("requests.post", post)
    monkeypatch.setattr("requests.Session.post", post)
    assert webpush.send({"user_id": "u", "push_subs": [s]}, "Apple (AAPL) above 250", "It is at 251.", "AAPL") == 1
    plain = json.loads(http_ece.decrypt(sent["data"], private_key=device, auth_secret=b"0123456789abcdef", version="aes128gcm"))
    assert plain["title"] == "Apple (AAPL) above 250" and plain["body"] == "It is at 251."
    claims = sent["headers"]["Authorization"].split("t=")[1].split(",")[0].split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(claims + "=" * (-len(claims) % 4)))
    assert claims["aud"] == "https://fcm.googleapis.com" and claims["sub"] == webpush.APP_URL


def test_a_device_that_was_turned_off_is_forgotten_and_others_still_get_it(rest, monkeypatch):
    old, new = sub("https://web.push.apple.com/old")[1], sub("https://web.push.apple.com/new")[1]
    row = {"user_id": "u", "push_subs": [old, new]}
    rest["user_data"].append(dict(row))
    monkeypatch.setattr(webpush, "_post", lambda s, p, k: 410 if s is old else 201)
    assert webpush.send(row, "t", "b") == 1
    assert rest["user_data"][0]["push_subs"] == [new]


def test_nobody_reached_counts_as_a_failure(rest, monkeypatch):
    monkeypatch.setattr(webpush, "_post", lambda s, p, k: 500)
    with pytest.raises(RuntimeError):
        webpush.send({"user_id": "u", "push_subs": [sub()[1]]}, "t", "b")
