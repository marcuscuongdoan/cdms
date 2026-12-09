"""Emulated Vietful Inventory Service (Products API subset).

Mirrors real paths/params/DTOs from docs/vietful-openapi.json:
  POST /auth/realms/{realm}/protocol/openid-connect/token
  GET  /api/v1/Products                      (plain array, PageIndex from 0)
  GET  /api/v1/Products/{partnerSKU}
  POST /api/v1/Products                      (array of CreateProductDto)
  PUT  /api/v1/Products/{id}
  PUT  /api/v1/Products/{id}/activate | /de-activate
  POST /api/v1/WebhookSubscribers            ({"endpoint": url})
Emulator-only control plane under /_admin (faults, mutator, snapshot for test oracles).
"""
import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Form, HTTPException, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import auth
from .faults import FaultInjectionMiddleware, faults
from .models import (CreateProductDto, CreateProductResponseDto, ProductDto,
                     UpdateProductDto, WebhookSubscriberDto)
from .mutator import Mutator
from .settings import settings
from .store import ProductStore
from .webhooks import dispatcher

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("vietful")

store = ProductStore(faker_seed=settings.faker_seed, state_file=settings.state_file)
mutator = Mutator(store)


@asynccontextmanager
async def lifespan(app: FastAPI):
    how = store.load_or_seed(settings.seed_products)
    log.info("product store %s: %d products", how, store.count())
    dispatcher.load()
    await dispatcher.start()
    store.subscribe(dispatcher.on_event)
    mutator.start()
    yield
    await mutator.stop()
    await dispatcher.stop()
    store.save()


app = FastAPI(title="Emulated Vietful Inventory Service", lifespan=lifespan)
app.add_middleware(FaultInjectionMiddleware)


@app.exception_handler(HTTPException)
async def vietful_error_shape(request, exc: HTTPException):
    """Real Vietful returns ExceptionErrorModel {code, errorMessage} at top level."""
    if isinstance(exc.detail, dict):
        return JSONResponse(status_code=exc.status_code, content=exc.detail, headers=exc.headers)
    return JSONResponse(status_code=exc.status_code,
                        content={"code": str(exc.status_code), "errorMessage": exc.detail}, headers=exc.headers)


def _err(status: int, code: str, msg: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "errorMessage": msg})


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "products": store.count()}


# ---------------------------------------------------------------- auth
@app.post("/auth/realms/{realm}/protocol/openid-connect/token")
def token(realm: str, grant_type: str = Form(...), client_id: str = Form(...),
          client_secret: str = Form(...), refresh_token: str | None = Form(None)) -> dict:
    return auth.issue_token(grant_type, client_id, client_secret, refresh_token)


# ---------------------------------------------------------------- products
api = [Depends(auth.require_token)]


def _csv(v: str | None) -> set[str] | None:
    return {s.strip() for s in v.split(",") if s.strip()} if v else None


@app.get("/api/v1/Products", response_model=list[ProductDto], dependencies=api)
def list_products(Keyword: str | None = None, PartnerSKUs: str | None = None, SKUs: str | None = None,
                  PageIndex: int = 0, PageSize: int = 10):
    if PageIndex < 0 or PageSize <= 0 or PageSize > 1000:
        raise _err(400, "BadRequest", "Invalid PageIndex/PageSize")
    recs = store.list_page(PageIndex, PageSize, Keyword, _csv(SKUs), _csv(PartnerSKUs))
    return [r.to_list_dto() for r in recs]


@app.get("/api/v1/Products/{partnerSKU}", dependencies=api)
def get_product(partnerSKU: str) -> dict:
    rec = store.get_by_partner_sku(partnerSKU)
    if rec is None:
        raise _err(400, "ProductNotFound", f"Product {partnerSKU} not found")
    return rec.to_detail_dto()


@app.post("/api/v1/Products", response_model=list[CreateProductResponseDto], dependencies=api)
def create_products(items: list[CreateProductDto]):
    out = []
    for dto in items:
        try:
            rec = store.create(dto)
        except ValueError as e:
            raise _err(400, "Duplicated", str(e))
        out.append(CreateProductResponseDto(productId=rec.productId, sku=rec.sku, partnerSKU=rec.partnerSKU))
    store.save()
    return out


@app.put("/api/v1/Products/{id}", status_code=204, dependencies=api)
def update_product(id: int, dto: UpdateProductDto) -> Response:
    try:
        store.update(id, dto)
    except KeyError:
        raise _err(400, "ProductNotFound", f"Product {id} not found")
    store.save()
    return Response(status_code=204)


@app.put("/api/v1/Products/{id}/activate", status_code=204, dependencies=api)
def activate(id: int) -> Response:
    return _set_active(id, True)


@app.put("/api/v1/Products/{id}/de-activate", status_code=204, dependencies=api)
def deactivate(id: int) -> Response:
    return _set_active(id, False)


def _set_active(id: int, active: bool) -> Response:
    try:
        store.set_active(id, active)
    except KeyError:
        raise _err(400, "ProductNotFound", f"Product {id} not found")
    store.save()
    return Response(status_code=204)


# ---------------------------------------------------------------- webhooks
@app.post("/api/v1/WebhookSubscribers", status_code=204, dependencies=api)
def register_webhook(dto: WebhookSubscriberDto) -> Response:
    dispatcher.add(dto.endpoint)
    return Response(status_code=204)


# ---------------------------------------------------------------- admin (emulator only)
class FaultsIn(BaseModel):
    error_rate: float | None = None
    latency_ms: int | None = None


class MutatorIn(BaseModel):
    paused: bool | None = None
    interval: float | None = None
    creates: int | None = None
    updates: int | None = None


@app.get("/_admin/stats")
def stats() -> dict:
    return {"products": store.count(), "mutator": {**mutator.stats, "paused": mutator.paused,
            "interval": mutator.interval, "creates": mutator.creates, "updates": mutator.updates},
            "faults": {"error_rate": faults.error_rate, "latency_ms": faults.latency_ms},
            "webhooks": {"subscribers": dispatcher.subscribers, **dispatcher.stats}}


@app.put("/_admin/faults")
def set_faults(body: FaultsIn) -> dict:
    if body.error_rate is not None:
        faults.error_rate = max(0.0, min(1.0, body.error_rate))
    if body.latency_ms is not None:
        faults.latency_ms = max(0, body.latency_ms)
    return {"error_rate": faults.error_rate, "latency_ms": faults.latency_ms}


@app.put("/_admin/mutator")
def set_mutator(body: MutatorIn) -> dict:
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(mutator, k, v)
    return stats()["mutator"]


@app.post("/_admin/mutate")
def mutate_now(creates: int = 0, updates: int = 0) -> dict:
    """Trigger a deterministic burst of changes (used by tests / spike scenarios)."""
    return mutator.tick(creates, updates)


@app.post("/_admin/revoke-tokens")
def revoke_tokens() -> dict:
    auth.revoke_all()
    return {"revoked": True}


@app.get("/_admin/snapshot")
def snapshot() -> JSONResponse:
    """Ground truth: every product as ProductDto. Test oracle for CDMS correctness."""
    return JSONResponse([r.to_list_dto().model_dump() for r in store.all()])
