"""Normalize a product payload and compute its content hash."""
import hashlib
import json

# Fields that change without the product itself changing (exclude from the hash)
VOLATILE_FIELDS: set[str] = set()  # TODO(step 3): fill after step 0, e.g. {"syncedAt"}


def normalize(product: dict) -> dict:
    return {k: product[k] for k in sorted(product) if k not in VOLATILE_FIELDS}


def content_hash(product: dict) -> str:
    raw = json.dumps(normalize(product), sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode()).hexdigest()
