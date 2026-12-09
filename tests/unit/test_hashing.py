import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "cdms"))

from app.core.hashing import content_hash  # noqa: E402


def test_hash_ignores_key_order():
    assert content_hash({"a": 1, "b": 2}) == content_hash({"b": 2, "a": 1})


def test_hash_detects_change():
    assert content_hash({"price": 1}) != content_hash({"price": 2})
