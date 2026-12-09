"""Build .xlsx files for tests."""
from io import BytesIO
from pathlib import Path

import openpyxl

HEADER = ["productId", "sku", "partnerSKU", "productName", "assetType", "hasSerial", "hasExpiration",
          "color", "size", "description", "isActive", "units", "categories"]


def row(pid, color="red", **over):
    r = {"productId": pid, "sku": f"SKU{pid}", "partnerSKU": f"P{pid}", "productName": f"Product {pid}",
         "assetType": "Goods", "hasSerial": False, "hasExpiration": False, "color": color, "size": "M",
         "description": "d", "isActive": True, "units": "PCS", "categories": "HOME:Home"}
    r.update(over)
    return [r[h] for h in HEADER]


def xlsx_bytes(rows, header=HEADER) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(header)
    for r in rows:
        ws.append(r)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def write_xlsx(path: Path, rows, header=HEADER) -> Path:
    path.write_bytes(xlsx_bytes(rows, header))
    return path
