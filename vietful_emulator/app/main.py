"""Emulated Vietful Inventory Service (Products API subset).

Step 1: skeleton only. Step 2 adds the Faker-backed store, a background mutator
and fault injection (VIETFUL_ERROR_RATE / VIETFUL_LATENCY_MS).
"""
from fastapi import FastAPI, HTTPException

app = FastAPI(title="Emulated Vietful Inventory Service")


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/products")
def list_products(page: int = 1, limit: int = 100, updatedFrom: str | None = None) -> dict:
    # TODO(step 2): paginate the Faker store, filter by updatedFrom, sort by (updatedAt, id)
    return {"data": [], "page": page, "limit": limit, "total": 0}


@app.get("/products/{product_id}")
def get_product(product_id: str) -> dict:
    # TODO(step 2)
    raise HTTPException(status_code=404, detail="not implemented yet")
