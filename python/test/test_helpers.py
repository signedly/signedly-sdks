import hashlib
import hmac

from signedly.helpers import verify_webhook_signature


def sign(secret, timestamp, body):
    digest = hmac.new(secret.encode(), f"{timestamp}.{body}".encode(), hashlib.sha256)
    return f"t={timestamp},v1={digest.hexdigest()}"


def test_a_good_signature_verifies():
    header = sign("whsec_x", 1000, '{"id":"1"}')
    assert verify_webhook_signature("whsec_x", header, b'{"id":"1"}', now=1000)


def test_wrong_secret_changed_body_or_old_signature_fail():
    header = sign("whsec_x", 1000, '{"id":"1"}')
    assert not verify_webhook_signature("whsec_y", header, b'{"id":"1"}', now=1000)
    assert not verify_webhook_signature("whsec_x", header, b'{"id":"2"}', now=1000)
    assert not verify_webhook_signature("whsec_x", header, b'{"id":"1"}', now=1301)
    assert not verify_webhook_signature("whsec_x", "garbage", b"{}", now=1000)



def test_during_a_secret_rotation_either_secrets_v1_verifies():
    body = '{"id":"1"}'
    new = sign("whsec_new", 1000, body).split(",v1=")[1]
    old = sign("whsec_old", 1000, body).split(",v1=")[1]
    for header in (f"t=1000,v1={new},v1={old}", f"t=1000,v1={old},v1={new}"):
        assert verify_webhook_signature("whsec_new", header, body.encode(), now=1000)
        assert verify_webhook_signature("whsec_old", header, body.encode(), now=1000)
        assert not verify_webhook_signature("whsec_other", header, body.encode(), now=1000)
    assert verify_webhook_signature("whsec_new", f"t=1000,v1=00,v1={new}", body, now=1000)
    assert not verify_webhook_signature("whsec_new", "t=1000,v1=00,v1=11", body, now=1000)
    assert not verify_webhook_signature("whsec_new", None, body, now=1000)

def test_the_client_logs_in_then_refreshes_before_expiry(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace

    from signedly import helpers

    calls = []
    now = [datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()]
    monkeypatch.setattr(helpers.time, "time", lambda: now[0])

    def token(name):
        start = datetime.fromtimestamp(now[0], tz=timezone.utc)
        return SimpleNamespace(
            access_token=f"{name}-{len(calls)}",
            refresh_token="r1",
            expiry_date=start + timedelta(hours=2),
            refresh_token_expiry_date=start + timedelta(days=7),
        )

    class FakeAuth:
        def get_access_token(self, request):
            made = token("access")
            calls.append(("token", request.client_id))
            return made

        def refresh_access_token(self, request):
            made = token("refreshed")
            calls.append(("refresh", request.refresh_token))
            return made

    client = helpers.SignedlyClient("id", "secret")
    client._auth = FakeAuth()
    config = client.configuration
    assert config.get_api_key_with_prefix("Bearer") == "Bearer access-0"
    assert config.get_api_key_with_prefix("Bearer") == "Bearer access-0"  # reused
    now[0] += 2 * 3600 - 60  # within RENEW_BEFORE of expiry
    assert config.get_api_key_with_prefix("Bearer") == "Bearer refreshed-1"
    assert calls == [("token", "id"), ("refresh", "r1")]


def test_requests_carry_the_token(monkeypatch):
    """The generated client adds the Authorization header from auth_settings(),
    which skips the hook unless "Bearer" is already in api_key."""
    from types import SimpleNamespace

    from signedly import helpers

    class FakeAuth:
        def get_access_token(self, request):
            return SimpleNamespace(
                access_token="tok-1",
                refresh_token=None,
                expiry_date=None,
                refresh_token_expiry_date=None,
            )

    client = helpers.SignedlyClient("id", "secret")
    client._auth = FakeAuth()
    settings = client.configuration.auth_settings()
    assert settings["Bearer"]["value"] == "Bearer tok-1"
    assert settings["Bearer"]["key"] == "Authorization"


def test_a_refused_refresh_token_falls_back_to_the_keys(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace

    from signedly import helpers
    from signedly.exceptions import ApiException

    calls = []
    now = [datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()]
    monkeypatch.setattr(helpers.time, "time", lambda: now[0])

    def token():
        start = datetime.fromtimestamp(now[0], tz=timezone.utc)
        return SimpleNamespace(
            access_token=f"access-{len(calls)}",
            refresh_token="r1",
            expiry_date=start + timedelta(hours=2),
            refresh_token_expiry_date=start + timedelta(days=7),
        )

    class FakeAuth:
        def get_access_token(self, request):
            calls.append("token")
            return token()

        def refresh_access_token(self, request):
            calls.append("refresh")
            raise ApiException(status=403, reason="Token not found")

    client = helpers.SignedlyClient("id", "secret")
    client._auth = FakeAuth()
    config = client.configuration
    assert config.get_api_key_with_prefix("Bearer") == "Bearer access-1"
    now[0] += 2 * 3600 - 60
    assert config.get_api_key_with_prefix("Bearer") == "Bearer access-3"
    assert calls == ["token", "refresh", "token"]


# 429 retries -------------------------------------------------------------------


def scripted_server(answers):
    """A local server answering each request with the next (status, headers);
    records each request's method, path, Authorization and body."""
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def handle_one(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            seen.append((self.command, self.path, self.headers.get("Authorization"), body))
            status, headers = answers.pop(0) if answers else (200, {})
            page = {"count": 0, "next": None, "previous": None, "results": []}
            data = json.dumps(page if status == 200 else {"detail": "Throttled."}).encode()
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = handle_one

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_port}", seen, server


def logged_in(host, **kwargs):
    from types import SimpleNamespace

    from signedly import helpers

    tokens = iter(range(1, 100))

    class FakeAuth:
        def get_access_token(self, request):
            return SimpleNamespace(
                access_token=f"tok-{next(tokens)}",
                refresh_token=None,
                expiry_date=None,  # expired at once: every ask fetches a new one
                refresh_token_expiry_date=None,
            )

    client = helpers.SignedlyClient("id", "secret", host=host, **kwargs)
    client._auth = FakeAuth()
    return client


def documents_api(client):
    from signedly.api.documents_api import DocumentsApi

    return DocumentsApi(client.api_client)


def test_a_429_with_retry_after_is_sent_again_after_the_wait(monkeypatch):
    from signedly import helpers

    waits = []
    monkeypatch.setattr(helpers.time, "sleep", waits.append)
    host, seen, server = scripted_server([(429, {"Retry-After": "7"})])
    try:
        assert documents_api(logged_in(host)).list_documents().count == 0
    finally:
        server.shutdown()
    assert waits == [7]
    assert [method for method, *_ in seen] == ["GET", "GET"]
    # The token is asked for again before the second try (the wait may outlast it).
    assert seen[0][2] != seen[1][2] and seen[1][2].startswith("Bearer tok-")


def test_three_429s_then_the_fourth_raises_the_429(monkeypatch):
    import pytest

    from signedly import helpers
    from signedly.exceptions import ApiException

    waits = []
    monkeypatch.setattr(helpers.time, "sleep", waits.append)
    host, seen, server = scripted_server([(429, {"Retry-After": "1"})] * 4)
    try:
        with pytest.raises(ApiException) as refused:
            documents_api(logged_in(host)).list_documents()
    finally:
        server.shutdown()
    assert refused.value.status == 429
    assert waits == [1, 1, 1] and len(seen) == 4


def test_a_long_retry_after_waits_at_most_60_seconds(monkeypatch):
    from signedly import helpers

    waits = []
    monkeypatch.setattr(helpers.time, "sleep", waits.append)
    host, _, server = scripted_server([(429, {"Retry-After": "3600"})])
    try:
        documents_api(logged_in(host)).list_documents()
    finally:
        server.shutdown()
    assert waits == [60]


def test_a_429_without_retry_after_raises_at_once(monkeypatch):
    """The monthly test-document limit answers 429 without Retry-After: waiting
    a minute can't help."""
    import pytest

    from signedly import helpers
    from signedly.exceptions import ApiException

    waits = []
    monkeypatch.setattr(helpers.time, "sleep", waits.append)
    for headers in ({}, {"Retry-After": "soon"}, {"Retry-After": "-1"}):
        host, seen, server = scripted_server([(429, headers)])
        try:
            with pytest.raises(ApiException) as refused:
                documents_api(logged_in(host)).list_documents()
        finally:
            server.shutdown()
        assert refused.value.status == 429 and len(seen) == 1, headers
    assert waits == []


def test_retries_zero_turns_it_off(monkeypatch):
    import pytest

    from signedly import helpers
    from signedly.exceptions import ApiException

    monkeypatch.setattr(helpers.time, "sleep", lambda s: None)
    host, seen, server = scripted_server([(429, {"Retry-After": "1"})])
    try:
        with pytest.raises(ApiException):
            documents_api(logged_in(host, retries=0)).list_documents()
    finally:
        server.shutdown()
    assert len(seen) == 1


def test_an_upload_is_sent_again_whole(monkeypatch):
    from signedly import helpers

    monkeypatch.setattr(helpers.time, "sleep", lambda s: None)
    host, seen, server = scripted_server([(429, {"Retry-After": "0"})])
    try:
        documents_api(logged_in(host)).upload_document_with_http_info(
            file=("t.pdf", b"%PDF-1.4 retried"), name="t", type=2
        )
    except Exception:
        pass  # the scripted 200 isn't a document; only the two bodies matter here
    finally:
        server.shutdown()
    first, second = seen[0][3], seen[1][3]
    assert b"%PDF-1.4 retried" in first and b"%PDF-1.4 retried" in second
