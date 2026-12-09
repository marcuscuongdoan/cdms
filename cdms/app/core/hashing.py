"""Normalize a Vietful ProductDto, hash it, and diff two normalized snapshots.

Normalization makes equal products hash equal regardless of how they arrived
(API JSON, webhook, Excel row):
  * only TRACKED_FIELDS are kept (unknown/extra fields are ignored), missing -> None
  * strings are stripped, "" -> None (Excel blanks)
  * list fields: None -> [], units sorted, categories sorted by (code, name)
"""
import hashlib
import json
from typing import Any

TRACKED_FIELDS = (
    "productId", "sku", "partnerSKU", "productName", "assetType", "hasSerial",
    "hasExpiration", "color", "size", "description", "isActive", "units", "categories",
)


def _clean(v: Any) -> Any:
    if isinstance(v, str):
        v = v.strip()
        return v or None
    return v


def normalize(product: dict) -> dict:
    out: dict[str, Any] = {}
    for f in TRACKED_FIELDS:
        v = _clean(product.get(f))
        if f == "units":
            v = sorted(u for u in (_clean(x) for x in (v or [])) if u)
        elif f == "categories":
            cats = []
            for c in v or []:
                code, name = _clean(c.get("categoryCode")), _clean(c.get("categoryName"))
                if code or name:
                    cats.append({"categoryCode": code, "categoryName": name})
            v = sorted(cats, key=lambda c: (c["categoryCode"] or "", c["categoryName"] or ""))
        elif f == "productId" and v is not None:
            v = int(v)
        out[f] = v
    return out


def hash_normalized(norm: dict) -> str:
    raw = json.dumps(norm, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def content_hash(product: dict) -> str:
    return hash_normalized(normalize(product))


def diff(old: dict, new: dict) -> dict:
    """Field-level diff of two normalized snapshots: {field: {"old": .., "new": ..}}."""
    return {k: {"old": old.get(k), "new": new.get(k)}
            for k in sorted(set(old) | set(new)) if old.get(k) != new.get(k)}
