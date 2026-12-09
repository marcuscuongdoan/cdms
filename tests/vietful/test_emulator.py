def test_requires_token(client):
    assert client.get("/api/v1/Products").status_code == 401


def test_bad_client_credentials(client):
    r = client.post("/auth/realms/aad/protocol/openid-connect/token",
                    data={"grant_type": "client_credentials", "client_id": "x", "client_secret": "y"})
    assert r.status_code == 400
    assert r.json()["errorMessage"] == "Invalid Client"


def test_refresh_token_flow(client):
    t = client.post("/auth/realms/aad/protocol/openid-connect/token",
                    data={"grant_type": "client_credentials", "client_id": "cdms", "client_secret": "dev-secret"}).json()
    r = client.post("/auth/realms/aad/protocol/openid-connect/token",
                    data={"grant_type": "refresh_token", "client_id": "cdms", "client_secret": "dev-secret",
                          "refresh_token": t["refresh_token"]})
    assert r.status_code == 200
    # refresh tokens are single-use
    r2 = client.post("/auth/realms/aad/protocol/openid-connect/token",
                     data={"grant_type": "refresh_token", "client_id": "cdms", "client_secret": "dev-secret",
                           "refresh_token": t["refresh_token"]})
    assert r2.status_code == 400


def test_revoke_forces_401(client, auth_headers):
    assert client.get("/api/v1/Products", headers=auth_headers).status_code == 200
    client.post("/_admin/revoke-tokens")
    assert client.get("/api/v1/Products", headers=auth_headers).status_code == 401


def test_list_is_plain_array_and_paginates(client, auth_headers):
    seen = []
    page = 0
    while True:
        r = client.get("/api/v1/Products", params={"PageIndex": page, "PageSize": 10}, headers=auth_headers)
        assert r.status_code == 200
        items = r.json()
        assert isinstance(items, list)
        seen += items
        if len(items) < 10:
            break
        page += 1
    assert len(seen) == 25
    assert [p["productId"] for p in seen] == list(range(1, 26))
    assert set(seen[0]) == {"productId", "sku", "partnerSKU", "productName", "assetType", "hasSerial",
                            "hasExpiration", "color", "size", "description", "isActive", "units", "categories"}


def test_filter_by_skus(client, auth_headers):
    r = client.get("/api/v1/Products", params={"SKUs": "SKU0000001,SKU0000003"}, headers=auth_headers)
    assert [p["sku"] for p in r.json()] == ["SKU0000001", "SKU0000003"]


def test_detail_by_partner_sku(client, auth_headers):
    first = client.get("/api/v1/Products", params={"PageSize": 1}, headers=auth_headers).json()[0]
    d = client.get(f"/api/v1/Products/{first['partnerSKU']}", headers=auth_headers).json()
    assert d["productId"] == first["productId"]
    assert "sellingPrice" in d["units"][0]


def test_create_update_deactivate(client, auth_headers):
    r = client.post("/api/v1/Products", headers=auth_headers, json=[
        {"sku": "NEW-1", "partnerSKU": "PNEW-1", "productName": "Test product", "unitCode": "PCS"}])
    assert r.status_code == 200
    pid = r.json()[0]["productId"]
    assert client.put(f"/api/v1/Products/{pid}", headers=auth_headers,
                      json={"color": "Red"}).status_code == 204
    assert client.put(f"/api/v1/Products/{pid}/de-activate", headers=auth_headers).status_code == 204
    p = client.get("/api/v1/Products", params={"SKUs": "NEW-1"}, headers=auth_headers).json()[0]
    assert p["color"] == "Red" and p["isActive"] is False and p["units"] == ["PCS"]
    # duplicate sku rejected with Vietful error shape
    r = client.post("/api/v1/Products", headers=auth_headers, json=[
        {"sku": "NEW-1", "partnerSKU": "PNEW-2", "productName": "dup"}])
    assert r.status_code == 400 and r.json()["code"] == "Duplicated"


def test_admin_mutate_changes_snapshot(client):
    before = client.get("/_admin/snapshot").json()
    client.post("/_admin/mutate", params={"creates": 5, "updates": 10})
    after = client.get("/_admin/snapshot").json()
    assert len(after) == len(before) + 5


def test_fault_injection(client, auth_headers):
    client.put("/_admin/faults", json={"error_rate": 1.0})
    r = client.get("/api/v1/Products", headers=auth_headers)
    assert r.status_code == 500 and r.json()["code"] == "InjectedFault"
    assert client.get("/health").status_code == 200  # only /api/v1 is affected
    client.put("/_admin/faults", json={"error_rate": 0.0})
    assert client.get("/api/v1/Products", headers=auth_headers).status_code == 200


def test_state_persists_across_restart(client, auth_headers, tmp_path):
    client.post("/_admin/mutate", params={"creates": 3, "updates": 0})
    import json
    state = json.loads((tmp_path / "state.json").read_text())
    assert len(state["products"]) == 28 and state["next_id"] == 29


def test_webhook_subscribers_persist(client, auth_headers, tmp_path):
    r = client.post("/api/v1/WebhookSubscribers", json={"endpoint": "http://cdms:8000/webhooks/products"},
                    headers=auth_headers)
    assert r.status_code == 204
    import json
    saved = json.loads((tmp_path / "state.json.subscribers.json").read_text())
    assert saved == ["http://cdms:8000/webhooks/products"]
