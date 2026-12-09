"""Generate a product .xlsx in the format CDMS accepts (see docs/ingestion.md).

    python gen_excel.py --out products.xlsx --rows 1000
    python gen_excel.py --out vietful.xlsx --from-vietful http://localhost:8001 --change-rate 0.1

* --rows N new products (ids from --id-start), or --from-vietful exports the emulator's
  current products (ground truth snapshot) so most rows are UNCHANGED for CDMS.
* --dup-rate     fraction of products repeated identically later in the file (=> UNCHANGED)
* --change-rate  fraction of products that appear again later with one field changed (=> UPDATE)
* --invalid-rate fraction of rows broken on purpose (=> reported as invalid rows)
Prints a JSON summary with the EXPECTED outcomes for a fresh CDMS.
"""
import argparse
import json
import random

import httpx
import openpyxl

from fake_products import ProductFaker

HEADER = ["productId", "sku", "partnerSKU", "productName", "assetType", "hasSerial", "hasExpiration",
          "color", "size", "description", "isActive", "units", "categories"]


def to_row(p: dict) -> list:
    out = []
    for h in HEADER:
        v = p.get(h)
        if h == "units":
            v = ";".join(v or [])
        elif h == "categories":
            v = ";".join(f"{c.get('categoryCode') or ''}:{c.get('categoryName') or ''}" for c in v or [])
        out.append(v)
    return out


def build_rows(products: list[dict], faker: ProductFaker, change_rate: float, dup_rate: float,
               invalid_rate: float, rng: random.Random) -> tuple[list[list], dict]:
    rows, expected = [], {"products": len(products), "changed": 0, "duplicated": 0, "invalid": 0}
    later: list[list] = []
    for p in products:
        if rng.random() < invalid_rate:
            bad = to_row(p)
            bad[HEADER.index("isActive")] = "maybe"
            rows.append(bad)
            expected["invalid"] += 1
            continue
        rows.append(to_row(p))
        r = rng.random()
        if r < dup_rate:  # a product gets a duplicate OR a change, never both (order would matter)
            later.append(to_row(p))
            expected["duplicated"] += 1
        elif r < dup_rate + change_rate:
            q = p
            while q == p:  # make sure it is a real change
                q = faker.mutate(p)
            later.append(to_row(q))
            expected["changed"] += 1
    rng.shuffle(later)
    expected["outcomes_on_empty_cdms"] = {
        "NEW": expected["products"] - expected["invalid"], "UPDATE": expected["changed"],
        "UNCHANGED": expected["duplicated"], "invalid_rows": expected["invalid"]}
    return rows + later, expected


def write_xlsx(path: str, rows: list[list]) -> None:
    wb = openpyxl.Workbook(write_only=True)
    ws = wb.create_sheet("products")
    ws.append(HEADER)
    for r in rows:
        ws.append(r)
    wb.save(path)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="products.xlsx")
    ap.add_argument("--rows", type=int, default=1000)
    ap.add_argument("--id-start", type=int, default=2_000_000)
    ap.add_argument("--from-vietful", default="", help="Vietful emulator URL: export its products instead")
    ap.add_argument("--change-rate", type=float, default=0.1)
    ap.add_argument("--dup-rate", type=float, default=0.05)
    ap.add_argument("--invalid-rate", type=float, default=0.01)
    ap.add_argument("--seed", type=int, default=11)
    args = ap.parse_args()

    faker, rng = ProductFaker(args.seed), random.Random(args.seed)
    if args.from_vietful:
        products = httpx.get(args.from_vietful.rstrip("/") + "/_admin/snapshot", timeout=30).json()
    else:
        products = [faker.product(args.id_start + i) for i in range(args.rows)]
    rows, expected = build_rows(products, faker, args.change_rate, args.dup_rate, args.invalid_rate, rng)
    write_xlsx(args.out, rows)
    print(json.dumps({"file": args.out, "rows": len(rows), "expected": expected}, indent=2))


if __name__ == "__main__":
    main()
