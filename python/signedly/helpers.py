"""Hand-written helpers, kept when the SDK is regenerated (.openapi-generator-ignore).

    from signedly.helpers import SignedlyClient, verify_webhook_signature
    from signedly.api.documents_api import DocumentsApi

    client = SignedlyClient(CLIENT_ID, CLIENT_SECRET)   # test keys work the same
    documents = DocumentsApi(client.api_client).list_documents()

The access token is fetched on the first call and renewed (refresh token, then
the keys again) shortly before it expires.

A call refused with 429 and a Retry-After header (too many calls this minute) is
sent again after that many seconds (at most 60), up to 3 times; then it raises
ApiException with the last 429. A 429 without Retry-After (this month's test
documents are used up) raises at once. A refused call did nothing, so sending it
again is safe, uploads and sends included. SignedlyClient(..., retries=0) turns
this off.
"""

import hashlib
import hmac
import threading
import time
from datetime import datetime, timezone

from urllib3.util.retry import Retry

from signedly.api.authentication_api import AuthenticationApi
from signedly.api_client import ApiClient
from signedly.configuration import Configuration
from signedly.exceptions import ApiException
from signedly.models.get_access_token_request import GetAccessTokenRequest
from signedly.models.refresh_access_token_request import RefreshAccessTokenRequest

LIVE_HOST = "https://l0ads.signedly.com"
RENEW_BEFORE = 120  # seconds before expiry
SIGNATURE_TOLERANCE = 300  # seconds
RETRIES = 3  # times a 429 with Retry-After is sent again
MAX_WAIT = 60  # seconds, the longest wait before sending it again


def _seconds(moment):
    if moment is None:
        return 0
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.timestamp()


def retry_after(response):
    """The seconds a 429 says to wait (its Retry-After header), or None."""
    if response.status != 429:
        return None
    try:
        seconds = int(str(response.getheader("Retry-After")).strip())
    except (TypeError, ValueError):
        return None
    return seconds if seconds >= 0 else None


class RetryingApiClient(ApiClient):
    """An ApiClient that sends a call refused with 429 and Retry-After again after
    that many seconds (at most `max_wait`), up to `retries` times."""

    def __init__(self, configuration=None, retries=RETRIES, max_wait=MAX_WAIT):
        configuration = configuration or Configuration()
        if configuration.retries is None:
            # urllib3's default retries a 429 GET itself, waiting as long as
            # Retry-After says (no cap) and with the same token: leave 429s to
            # call_api below, and keep its retries of failed connections.
            configuration.retries = Retry(3, respect_retry_after_header=False)
        super().__init__(configuration)
        self.retries, self.max_wait = retries, max_wait

    def call_api(
        self,
        method,
        url,
        header_params=None,
        body=None,
        post_params=None,
        _request_timeout=None,
    ):
        attempt = 0
        while True:
            # Copies: the REST client removes a multipart call's Content-Type from
            # the headers it gets, so a second try with the same dict sends no body.
            response = super().call_api(
                method,
                url,
                dict(header_params) if header_params is not None else None,
                body,
                list(post_params) if post_params is not None else None,
                _request_timeout,
            )
            wait = retry_after(response)
            if wait is None or attempt >= self.retries:
                return response
            response.read()  # frees the connection
            time.sleep(min(wait, self.max_wait))
            attempt += 1
            # The waits can outlast the token: ask for it again.
            if header_params and "Authorization" in header_params:
                bearer = self.configuration.auth_settings().get("Bearer")
                if bearer and bearer.get("value"):
                    header_params["Authorization"] = bearer["value"]


class SignedlyClient:
    """An ApiClient that logs in with the client ID and secret, keeps the
    access token fresh and sends a call refused with 429 and Retry-After again.
    Pass `api_client` to any generated API class."""

    def __init__(
        self, client_id, client_secret, host=LIVE_HOST, retries=RETRIES, max_wait=MAX_WAIT
    ):
        self.client_id, self.client_secret = client_id, client_secret
        self.configuration = Configuration(host=host)
        self.configuration.refresh_api_key_hook = self._ensure_token
        # Configuration.auth_settings() only asks for the key (and so runs the hook)
        # when "Bearer" is already in api_key; without this, requests carry no token.
        self.configuration.api_key["Bearer"] = ""
        self.api_client = RetryingApiClient(self.configuration, retries, max_wait)
        self._auth = AuthenticationApi(
            RetryingApiClient(Configuration(host=host), retries, max_wait)
        )
        self._lock = threading.Lock()
        self._expires = self._refresh_expires = 0
        self._refresh_token = None

    def _ensure_token(self, configuration):
        with self._lock:
            now = time.time()
            if now < self._expires - RENEW_BEFORE:
                return
            token = None
            if self._refresh_token and now < self._refresh_expires - RENEW_BEFORE:
                try:
                    token = self._auth.refresh_access_token(
                        RefreshAccessTokenRequest(refresh_token=self._refresh_token)
                    )
                except ApiException:
                    # A refused refresh token (signed out, or replaced) isn't
                    # fatal: log in again with the keys.
                    self._refresh_token = None
            if token is None:
                token = self._auth.get_access_token(
                    GetAccessTokenRequest(
                        client_id=self.client_id, client_secret=self.client_secret
                    )
                )
            self._refresh_token = token.refresh_token or self._refresh_token
            self._expires = _seconds(token.expiry_date)
            if token.refresh_token_expiry_date:
                self._refresh_expires = _seconds(token.refresh_token_expiry_date)
            configuration.api_key["Bearer"] = token.access_token
            configuration.api_key_prefix["Bearer"] = "Bearer"


def verify_webhook_signature(secret, signature_header, raw_body, now=None):
    """True if `Signedly-Signature` signs this raw body with the endpoint's secret
    and was made within 5 minutes. Pass the body exactly as received (bytes). With
    several v1 values (a secret rotation), any of them may match."""
    # During a secret rotation the header carries one v1 per secret
    # (t=…,v1=<new>,v1=<old>): any of them may match.
    timestamp, signatures = None, []
    for item in (signature_header or "").split(","):
        key, _, value = item.partition("=")
        if key == "t":
            timestamp = value
        elif key == "v1" and value:
            signatures.append(value)
    try:
        timestamp = int(timestamp)
    except (TypeError, ValueError):
        return False
    if not signatures:
        return False
    if abs((time.time() if now is None else now) - timestamp) > SIGNATURE_TOLERANCE:
        return False
    body = raw_body.decode() if isinstance(raw_body, bytes) else raw_body
    expected = hmac.new(
        secret.encode(), f"{timestamp}.{body}".encode(), hashlib.sha256
    ).hexdigest()
    return any(hmac.compare_digest(signature, expected) for signature in signatures)
