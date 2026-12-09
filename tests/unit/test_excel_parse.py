import pytest

from app.core.hashing import content_hash
from app.ingestion.excel import ExcelFormatError, RowError, map_header, read_rows, row_to_product
from tests.excel_helpers import HEADER, row, write_xlsx

FIELDS = map_header(HEADER)


def test_row_maps_to_same_hash_as_api_payload():
    api = {"productId": 1, "sku": "SKU1", "partnerSKU": "P1", "productName": "Product 1", "assetType": "Goods",
           "hasSerial": False, "hasExpiration": False, "color": "red", "size": "M", "description": "d",
           "isActive": True, "units": ["PCS"], "categories": [{"categoryCode": "HOME", "categoryName": "Home"}]}
    assert content_hash(row_to_product(FIELDS, tuple(row(1)))) == content_hash(api)


@pytest.mark.parametrize("v,expected", [(True, True), ("yes", True), (1, True), ("FALSE", False), (0, False)])
def test_booleans(v, expected):
    assert row_to_product(FIELDS, tuple(row(1, isActive=v)))["isActive"] is expected


def test_units_and_categories_formats():
    p = row_to_product(FIELDS, tuple(row(1, units="PCS; BOX", categories='[{"categoryCode":"A","categoryName":"x"}]')))
    assert p["units"] == ["PCS", "BOX"]
    assert p["categories"] == [{"categoryCode": "A", "categoryName": "x"}]
    p = row_to_product(FIELDS, tuple(row(1, units=None, categories="A:Alpha;B")))
    assert p["units"] == [] and p["categories"][1] == {"categoryCode": "B", "categoryName": None}


def test_numeric_cells_become_strings_and_float_ids_ints():
    p = row_to_product(FIELDS, tuple(row(5.0, sku=12345.0)))
    assert p["productId"] == 5 and p["sku"] == "12345"


@pytest.mark.parametrize("over", [{"productId": None}, {"productId": "abc"}, {"isActive": "maybe"},
                                  {"hasSerial": None}, {"units": "[broken"}])
def test_invalid_rows(over):
    with pytest.raises(RowError):
        row_to_product(FIELDS, tuple(row(1, **over)))


def test_header_is_case_insensitive_and_requires_all_columns():
    assert map_header([h.upper() for h in HEADER] + ["extra"])[-1] is None
    with pytest.raises(ExcelFormatError, match="color"):
        map_header([h for h in HEADER if h != "color"])


def test_read_rows_skips_empty_rows_and_keeps_excel_row_numbers(tmp_path):
    path = write_xlsx(tmp_path / "f.xlsx", [row(1), [None] * len(HEADER), row(2)])
    fields, rows = read_rows(path)
    assert [n for n, _ in rows] == [2, 4]


def test_read_rows_rejects_garbage(tmp_path):
    (tmp_path / "x.xlsx").write_bytes(b"PK not really a zip")
    with pytest.raises(ExcelFormatError):
        read_rows(tmp_path / "x.xlsx")
