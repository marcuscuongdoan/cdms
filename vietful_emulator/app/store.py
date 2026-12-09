"""In-memory product store seeded with Faker, optionally persisted to a JSON file.

Every create/update emits an event to registered listeners (webhook dispatcher).
Persistence lets the emulator survive restarts during failure tests; without a state
file a restart re-seeds deterministically (same faker seed => same initial products).
"""
import json
import os
import random
import threading
import uuid
from datetime import datetime, timezone
from typing import Callable

from faker import Faker

from .models import CategoryItem, CreateProductDto, ProductRecord, UnitBriefItem, UpdateProductDto

CATEGORIES = [
    ("ELEC", "Electronics"), ("FASH", "Fashion"), ("HOME", "Home & Living"),
    ("BEAU", "Beauty"), ("FOOD", "Food & Beverage"), ("TOYS", "Toys"), ("SPRT", "Sports"),
]
UNITS = [("PCS", "Piece"), ("BOX", "Box"), ("PACK", "Pack"), ("SET", "Set")]
SIZES = ["XS", "S", "M", "L", "XL", None]
ASSET_TYPES = ["Goods", "Material", "Asset"]

Listener = Callable[[dict], None]


class ProductStore:
    def __init__(self, faker_seed: int = 42, state_file: str = ""):
        self._lock = threading.RLock()
        self._products: dict[int, ProductRecord] = {}
        self._next_id = 1
        self._listeners: list[Listener] = []
        self._state_file = state_file
        self.fake = Faker(["vi_VN", "en_US"])
        Faker.seed(faker_seed)
        self.rng = random.Random(faker_seed)

    # ---------- events ----------
    def subscribe(self, fn: Listener) -> None:
        self._listeners.append(fn)

    def _emit(self, event_type: str, rec: ProductRecord) -> None:
        event = {
            "eventId": str(uuid.uuid4()),
            "eventType": event_type,
            "occurredAt": datetime.now(timezone.utc).isoformat(),
            "data": rec.to_list_dto().model_dump(),
        }
        for fn in self._listeners:
            fn(event)

    # ---------- faker ----------
    def _fake_units(self) -> list[UnitBriefItem]:
        out = []
        for code, name in self.rng.sample(UNITS, k=self.rng.randint(1, 2)):
            cost = round(self.rng.uniform(10_000, 2_000_000), -3)
            out.append(UnitBriefItem(
                unitCode=code, unitName=name,
                length=round(self.rng.uniform(5, 80), 1), width=round(self.rng.uniform(5, 60), 1),
                height=round(self.rng.uniform(1, 50), 1), weight=round(self.rng.uniform(0.05, 20), 2),
                costPrice=cost, sellingPrice=round(cost * self.rng.uniform(1.1, 1.8), -3),
            ))
        return out

    def _fake_categories(self) -> list[CategoryItem]:
        return [CategoryItem(categoryCode=c, categoryName=n)
                for c, n in self.rng.sample(CATEGORIES, k=self.rng.randint(1, 2))]

    def _fake_record(self, pid: int) -> ProductRecord:
        noun = self.fake["en_US"].word().capitalize()
        return ProductRecord(
            productId=pid,
            sku=f"SKU{pid:07d}",
            partnerSKU=f"P-{self.fake['en_US'].bothify('??###').upper()}-{pid}",
            productName=f"{self.fake['en_US'].color_name()} {noun} {self.rng.randint(1, 999)}",
            assetType=self.rng.choice(ASSET_TYPES),
            hasSerial=self.rng.random() < 0.2,
            isExpiryDate=self.rng.random() < 0.3,
            color=self.fake["en_US"].safe_color_name(),
            size=self.rng.choice(SIZES),
            description=self.fake["vi_VN"].sentence(nb_words=10),
            isActive=True,
            packingNote=self.rng.choice([None, "Fragile", "Keep dry", "This side up"]),
            avatarURL=f"https://picsum.photos/seed/{pid}/200",
            hsCode=str(self.rng.randint(1000, 9999)),
            countryOfOrigin=self.rng.choice(["VN", "CN", "JP", "KR", "TH", "US"]),
            refCode=self.fake["en_US"].bothify("REF-####"),
            units=self._fake_units(),
            categories=self._fake_categories(),
        )

    # ---------- lifecycle ----------
    def seed(self, n: int) -> None:
        with self._lock:
            for _ in range(n):
                rec = self._fake_record(self._next_id)
                self._products[rec.productId] = rec
                self._next_id += 1

    def load_or_seed(self, n: int) -> str:
        if self._state_file and os.path.exists(self._state_file):
            with open(self._state_file, encoding="utf-8") as f:
                data = json.load(f)
            with self._lock:
                self._products = {p["productId"]: ProductRecord(**p) for p in data["products"]}
                self._next_id = data["next_id"]
            return "loaded"
        self.seed(n)
        self.save()
        return "seeded"

    def save(self) -> None:
        if not self._state_file:
            return
        with self._lock:
            data = {"next_id": self._next_id,
                    "products": [p.model_dump() for p in self._products.values()]}
        os.makedirs(os.path.dirname(self._state_file) or ".", exist_ok=True)
        tmp = self._state_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, self._state_file)  # atomic

    # ---------- queries ----------
    def count(self) -> int:
        return len(self._products)

    def list_page(self, page_index: int, page_size: int, keyword: str | None = None,
             skus: set[str] | None = None, partner_skus: set[str] | None = None) -> list[ProductRecord]:
        with self._lock:
            items = sorted(self._products.values(), key=lambda p: p.productId)
        if keyword:
            k = keyword.lower()
            items = [p for p in items if k in p.sku.lower() or k in p.productName.lower()]
        if skus:
            items = [p for p in items if p.sku in skus]
        if partner_skus:
            items = [p for p in items if p.partnerSKU in partner_skus]
        start = page_index * page_size
        return items[start:start + page_size]

    def get_by_partner_sku(self, partner_sku: str) -> ProductRecord | None:
        with self._lock:
            return next((p for p in self._products.values() if p.partnerSKU == partner_sku), None)

    def get(self, pid: int) -> ProductRecord | None:
        return self._products.get(pid)

    def all(self) -> list[ProductRecord]:
        with self._lock:
            return sorted(self._products.values(), key=lambda p: p.productId)

    # ---------- commands ----------
    def create(self, dto: CreateProductDto) -> ProductRecord:
        with self._lock:
            if any(p.sku == dto.sku or p.partnerSKU == dto.partnerSKU for p in self._products.values()):
                raise ValueError(f"SKU/PartnerSKU already exists: {dto.sku}/{dto.partnerSKU}")
            rec = ProductRecord(
                productId=self._next_id, sku=dto.sku, partnerSKU=dto.partnerSKU,
                productName=dto.productName, assetType=dto.assetType, color=dto.color,
                size=dto.size, description=dto.description, isExpiryDate=dto.isExpiryDate,
                hasSerial=dto.isTrackingSerial,
                units=[UnitBriefItem(unitCode=dto.unitCode, unitName=dto.unitName)] if dto.unitCode else [],
                categories=dto.categories or [],
            )
            self._products[rec.productId] = rec
            self._next_id += 1
        self._emit("product.created", rec)
        return rec

    def create_fake(self) -> ProductRecord:
        with self._lock:
            rec = self._fake_record(self._next_id)
            self._products[rec.productId] = rec
            self._next_id += 1
        self._emit("product.created", rec)
        return rec

    def update(self, pid: int, dto: UpdateProductDto) -> ProductRecord:
        with self._lock:
            rec = self._products.get(pid)
            if rec is None:
                raise KeyError(pid)
            patch = dto.model_dump(exclude_unset=True)
            if "isTrackingSerial" in patch:
                patch["hasSerial"] = patch.pop("isTrackingSerial")
            rec = rec.model_copy(update=patch)
            if "categories" in patch:
                rec.categories = dto.categories or []
            self._products[pid] = rec
        self._emit("product.updated", rec)
        return rec

    def set_active(self, pid: int, active: bool) -> ProductRecord:
        with self._lock:
            rec = self._products.get(pid)
            if rec is None:
                raise KeyError(pid)
            if rec.isActive == active:
                return rec  # no-op, no event
            rec = rec.model_copy(update={"isActive": active})
            self._products[pid] = rec
        self._emit("product.updated", rec)
        return rec

    def mutate_random(self) -> ProductRecord | None:
        """Apply one realistic random change to a random existing product."""
        with self._lock:
            if not self._products:
                return None
            pid = self.rng.choice(list(self._products))
        kind = self.rng.choice(["name", "color", "size", "description", "category", "active"])
        if kind == "active":
            return self.set_active(pid, not self._products[pid].isActive)
        patch = {
            "name": lambda: UpdateProductDto(productName=f"{self.fake['en_US'].color_name()} "
                                             f"{self.fake['en_US'].word().capitalize()} {self.rng.randint(1, 999)}"),
            "color": lambda: UpdateProductDto(color=self.fake["en_US"].safe_color_name()),
            "size": lambda: UpdateProductDto(size=self.rng.choice([s for s in SIZES if s])),
            "description": lambda: UpdateProductDto(description=self.fake["vi_VN"].sentence(nb_words=10)),
            "category": lambda: UpdateProductDto(categories=self._fake_categories()),
        }[kind]()
        return self.update(pid, patch)
