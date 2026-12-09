"""Async client for the (emulated or real) Vietful Products API.

* OAuth2 client_credentials with token caching; refresh_token when possible;
  re-authenticate once on 401 (token revoked/expired early).
* Retries with exponential backoff + jitter on network errors, timeouts, 5xx and 429.
  Other 4xx are not retried (VietfulError).
"""
import asyncio
import logging
import time

import httpx
from tenacity import AsyncRetrying, retry_if_exception_type, stop_after_attempt, wait_exponential_jitter

from app.config import RetryCfg, VietfulCfg

log = logging.getLogger("cdms.vietful")
EARLY_RENEW_SECONDS = 30


class VietfulError(Exception):
    """Non-retryable error response from Vietful."""

    def __init__(self, status: int, body: str):
        super().__init__(f"Vietful HTTP {status}: {body[:200]}")
        self.status = status


class RetryableStatus(Exception):
    def __init__(self, status: int):
        super().__init__(f"retryable Vietful HTTP {status}")
        self.status = status


class VietfulClient:
    def __init__(self, cfg: VietfulCfg, retry: RetryCfg, transport: httpx.AsyncBaseTransport | None = None):
        self.cfg, self.retry_cfg = cfg, retry
        self._http = httpx.AsyncClient(base_url=cfg.base_url, timeout=cfg.timeout_seconds, transport=transport)
        self._lock = asyncio.Lock()
        self._access: str | None = None
        self._access_exp = 0.0
        self._refresh: str | None = None
        self._refresh_exp = 0.0

    async def aclose(self) -> None:
        await self._http.aclose()

    # ------------------------------------------------------------------ auth
    async def _token(self, force: bool = False, stale: str | None = None) -> str:
        async with self._lock:
            now = time.monotonic()
            if self._access and not force and now < self._access_exp - EARLY_RENEW_SECONDS:
                return self._access
            if force and stale is not None and self._access != stale:
                return self._access  # another task already renewed it
            data = None
            a = self.cfg.auth
            if self._refresh and now < self._refresh_exp - EARLY_RENEW_SECONDS:
                r = await self._http.post(a.token_url, data={
                    "grant_type": "refresh_token", "client_id": a.client_id,
                    "client_secret": a.client_secret, "refresh_token": self._refresh})
                if r.status_code == 200:
                    data = r.json()
            if data is None:
                r = await self._http.post(a.token_url, data={
                    "grant_type": "client_credentials", "client_id": a.client_id, "client_secret": a.client_secret})
                if r.status_code >= 500:
                    raise RetryableStatus(r.status_code)
                if r.status_code != 200:
                    raise VietfulError(r.status_code, r.text)
                data = r.json()
            now = time.monotonic()
            self._access, self._access_exp = data["access_token"], now + float(data["expires_in"])
            self._refresh = data.get("refresh_token")
            self._refresh_exp = now + float(data.get("refresh_expires_in") or 0)
            return self._access

    # ------------------------------------------------------------------ requests
    async def _request(self, method: str, path: str, **kw) -> httpx.Response:
        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(self.retry_cfg.max_attempts),
            wait=wait_exponential_jitter(initial=self.retry_cfg.initial_backoff_seconds,
                                         max=self.retry_cfg.max_backoff_seconds),
            retry=retry_if_exception_type((httpx.TransportError, RetryableStatus)),
            reraise=True,
        ):
            with attempt:
                if attempt.retry_state.attempt_number > 1:
                    log.warning("retrying %s %s (attempt %d)", method, path, attempt.retry_state.attempt_number)
                token = await self._token()
                r = await self._http.request(method, path, headers={"Authorization": f"Bearer {token}"}, **kw)
                if r.status_code == 401:
                    token = await self._token(force=True, stale=token)
                    r = await self._http.request(method, path, headers={"Authorization": f"Bearer {token}"}, **kw)
                if r.status_code >= 500 or r.status_code in (401, 429):
                    raise RetryableStatus(r.status_code)
                if r.status_code >= 400:
                    raise VietfulError(r.status_code, r.text)
                return r
        raise AssertionError("unreachable")

    async def list_products(self, page_index: int, page_size: int) -> list[dict]:
        r = await self._request("GET", "/api/v1/Products", params={"PageIndex": page_index, "PageSize": page_size})
        data = r.json()
        if not isinstance(data, list):
            raise VietfulError(r.status_code, "expected a JSON array")
        return data

    async def register_webhook(self, endpoint: str) -> None:
        await self._request("POST", "/api/v1/WebhookSubscribers", json={"endpoint": endpoint})
