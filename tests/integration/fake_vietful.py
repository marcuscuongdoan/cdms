"""In-process fake Vietful for CDMS tests (httpx.MockTransport) with failure injection."""
import secrets

import httpx

from app.config import RetryCfg, VietfulAuthCfg, VietfulCfg
from app.vietful_client import VietfulClient


def make_product(pid: int, **over) -> dict:
    p = {"productId": pid, "sku": f"SKU{pid}", "partnerSKU": f"P{pid}", "productName": f"Product {pid}",
         "assetType": "Goods", "hasSerial": False, "hasExpiration": False, "color": "red", "size": "M",
         "description": "d", "isActive": True, "units": ["PCS"],
         "categories": [{"categoryCode": "HOME", "categoryName": "Home"}]}
    p.update(over)
    return p


class FakeVietful:
    def __init__(self, n: int = 0):
        self.products = {i: make_product(i) for i in range(1, n + 1)}
        self.tokens: set[str] = set()
        self.token_requests = 0
        self.pages_requested: list[int] = []
        self.fail_pages: dict[int, int] = {}   # page -> remaining failures (-1 = forever)
        self.webhooks: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/protocol/openid-connect/token"):
            self.token_requests += 1
            t = secrets.token_hex(8)
            self.tokens.add(t)
            return httpx.Response(200, json={"access_token": t, "expires_in": 300, "refresh_token": "r" + t,
                                             "refresh_expires_in": 3600, "token_type": "bearer"})
        auth = request.headers.get("authorization", "")
        if auth.removeprefix("Bearer ") not in self.tokens:
            return httpx.Response(401, json={"code": "401", "errorMessage": "unauthorized"})
        if path == "/api/v1/Products":
            page = int(request.url.params.get("PageIndex", 0))
            size = int(request.url.params.get("PageSize", 10))
            self.pages_requested.append(page)
            left = self.fail_pages.get(page, 0)
            if left:
                if left > 0:
                    self.fail_pages[page] = left - 1
                return httpx.Response(500, json={"code": "InjectedFault", "errorMessage": "boom"})
            items = [self.products[k] for k in sorted(self.products)][page * size:(page + 1) * size]
            return httpx.Response(200, json=items)
        if path == "/api/v1/WebhookSubscribers":
            self.webhooks.append(request.read().decode())
            return httpx.Response(204)
        return httpx.Response(404)

    def client(self, max_attempts: int = 3) -> VietfulClient:
        cfg = VietfulCfg(base_url="http://vietful.test", page_size=10,
                         auth=VietfulAuthCfg(token_url="http://vietful.test/auth/realms/aad/protocol/openid-connect/token",
                                             client_id="cdms", client_secret="dev-secret"))
        retry = RetryCfg(max_attempts=max_attempts, initial_backoff_seconds=0.01, max_backoff_seconds=0.05)
        return VietfulClient(cfg, retry, transport=httpx.MockTransport(self.handler))
