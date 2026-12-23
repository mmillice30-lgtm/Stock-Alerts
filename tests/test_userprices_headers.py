from stockalerts.userprices import _headers


def test_new_secret_key_uses_apikey_header_only():
    h = _headers("sb_secret_abc")
    assert h["apikey"] == "sb_secret_abc" and "Authorization" not in h


def test_legacy_service_role_key_also_sends_bearer():
    h = _headers("eyJhbGciOi.legacy.jwt")
    assert h["Authorization"] == "Bearer eyJhbGciOi.legacy.jwt"
