"""Emulated Vietful Inventory Service (Products API subset).

Mirrors the real paths/params from docs/vietful-openapi.json.
Step 1: skeleton only. Step 2 adds the Faker-backed store, a background mutator,
OAuth2 token checks, webhook push and fault injection (VIETFUL_ERROR_RATE / VIETFUL_LATENCY_MS).
"""
from fastapi import FastAPI, HTTPException

app = FastAPI(title="Emulated Vietful Inventory Service")


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/auth/realms/{realm}/protocol/openid-connect/token")
def token(realm: str) -> dict:
    # TODO(step 2): validate client_credentials / refresh_token form, issue expiring tokens
    raise HTTPException(status_code=501, detail="not implemented yet")


@app.get("/api/v1/Products")
def list_products(
    Keyword: str | None = None,
    PartnerSKUs: str | None = None,
    SKUs: str | None = None,
    PageIndex: int = 0,
    PageSize: int = 10,
) -> list[dict]:
    # TODO(step 2): plain array of ProductDto, ordered by productId
    return []


@app.get("/api/v1/Products/{partnerSKU}")
def get_product(partnerSKU: str) -> dict:
    # TODO(step 2): ProductFullDetailDto
    raise HTTPException(status_code=404, detail="not implemented yet")


@app.post("/api/v1/WebhookSubscribers", status_code=204)
def register_webhook() -> None:
    # TODO(step 2, optional): store {"endpoint": url}, push product.created/updated events
    raise HTTPException(status_code=501, detail="not implemented yet")
