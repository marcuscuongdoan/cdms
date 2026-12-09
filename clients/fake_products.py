"""Faker-based ProductDto generator shared by the emulating clients.

Client-generated products use their own productId range by default (callback client
1_000_000+, Excel 2_000_000+) so they don't "fight" the products owned by the Vietful
emulator (polling would otherwise flip them back and forth).
"""
import random

from faker import Faker

CATEGORIES = [("ELEC", "Electronics"), ("FASH", "Fashion"), ("HOME", "Home & Living"),
              ("BEAU", "Beauty"), ("FOOD", "Food & Beverage"), ("TOYS", "Toys"), ("SPRT", "Sports")]
UNITS = ["PCS", "BOX", "PACK", "SET"]
SIZES = ["XS", "S", "M", "L", "XL", None]
MUTABLE_FIELDS = ["productName", "color", "size", "description", "categories", "isActive", "units"]


class ProductFaker:
    def __init__(self, seed: int = 7):
        self.rng = random.Random(seed)
        self.fake = Faker(["en_US", "vi_VN"])
        self.fake.seed_instance(seed)

    def categories(self) -> list[dict]:
        # sorted => two category lists are equal iff CDMS's normalized form is equal
        return [{"categoryCode": c, "categoryName": n}
                for c, n in sorted(self.rng.sample(CATEGORIES, k=self.rng.randint(1, 2)))]

    def product(self, pid: int) -> dict:
        en = self.fake["en_US"]
        return {
            "productId": pid,
            "sku": f"SKU{pid:07d}",
            "partnerSKU": f"C-{pid}",
            "productName": f"{en.color_name()} {en.word().capitalize()} {self.rng.randint(1, 999)}",
            "assetType": self.rng.choice(["Goods", "Material", "Asset"]),
            "hasSerial": self.rng.random() < 0.2,
            "hasExpiration": self.rng.random() < 0.3,
            "color": en.safe_color_name(),
            "size": self.rng.choice(SIZES),
            "description": self.fake["vi_VN"].sentence(nb_words=8),
            "isActive": True,
            "units": sorted(self.rng.sample(UNITS, k=self.rng.randint(1, 2))),
            "categories": self.categories(),
        }

    def mutate(self, p: dict) -> dict:
        """Return a copy with one field changed (may occasionally pick the same value: a no-op change)."""
        q = dict(p)
        f = self.rng.choice(MUTABLE_FIELDS)
        en = self.fake["en_US"]
        if f == "productName":
            q[f] = f"{en.color_name()} {en.word().capitalize()} {self.rng.randint(1, 999)}"
        elif f == "color":
            q[f] = en.safe_color_name()
        elif f == "size":
            q[f] = self.rng.choice(SIZES)
        elif f == "description":
            q[f] = self.fake["vi_VN"].sentence(nb_words=8)
        elif f == "categories":
            q[f] = self.categories()
        elif f == "isActive":
            q[f] = not p["isActive"]
        elif f == "units":
            q[f] = sorted(self.rng.sample(UNITS, k=self.rng.randint(1, 2)))
        return q
