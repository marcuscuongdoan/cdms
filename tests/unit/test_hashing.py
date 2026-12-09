from app.core.hashing import content_hash, diff, normalize

BASE = {"productId": 1, "sku": "SKU1", "partnerSKU": "P1", "productName": "Red Chair",
        "assetType": "Goods", "hasSerial": False, "hasExpiration": False, "color": "red",
        "size": "M", "description": "x", "isActive": True, "units": ["PCS", "BOX"],
        "categories": [{"categoryCode": "HOME", "categoryName": "Home"},
                       {"categoryCode": "ELEC", "categoryName": "Electronics"}]}


def test_hash_ignores_key_and_list_order():
    shuffled = dict(reversed(list(BASE.items())))
    shuffled["units"] = ["BOX", "PCS"]
    shuffled["categories"] = list(reversed(BASE["categories"]))
    assert content_hash(shuffled) == content_hash(BASE)


def test_hash_ignores_untracked_fields_and_blank_strings():
    noisy = {**BASE, "avatarURL": "http://x", "packingNote": "Fragile", "productName": "  Red Chair "}
    assert content_hash(noisy) == content_hash(BASE)
    assert normalize({**BASE, "size": ""})["size"] is None
    assert normalize({**BASE, "units": None})["units"] == []


def test_hash_detects_real_change():
    assert content_hash({**BASE, "color": "blue"}) != content_hash(BASE)
    assert content_hash({**BASE, "isActive": False}) != content_hash(BASE)


def test_diff_lists_only_changed_fields():
    d = diff(normalize(BASE), normalize({**BASE, "color": "blue", "size": "L"}))
    assert d == {"color": {"old": "red", "new": "blue"}, "size": {"old": "M", "new": "L"}}
