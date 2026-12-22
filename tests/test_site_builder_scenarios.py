from datetime import timedelta

from app.services.site_service import today_india


def test_customizer_draft_preview_and_publish_scenario(client, owner_headers):
    # 1. Default customizer returned initially
    r = client.get("/public/customizer")
    assert r.status_code == 200
    data = r.json()
    assert data["theme"]["preset"] == "heritage"
    assert len(data["sections"]) >= 10

    # 2. Invalid accent colour rejected with 422
    bad = client.put(
        "/site/customizer",
        headers=owner_headers,
        json={
            "theme": {"preset": "festive", "accent_color": "red"},
            "sections": data["sections"],
            "publish_now": True,
        },
    )
    assert bad.status_code == 422

    # 3. Save as draft: public stays heritage, staff & preview see monochrome
    reordered = list(reversed(data["sections"]))
    reordered[0]["enabled"] = False
    draft_res = client.put(
        "/site/customizer",
        headers=owner_headers,
        json={
            "theme": {
                "preset": "monochrome",
                "accent_color": "#bf830b",
                "show_visitor_counter": False,
                "show_live_clock": True,
                "show_locations_map": True,
            },
            "sections": reordered,
            "publish_now": False,
        },
    )
    assert draft_res.status_code == 200
    assert draft_res.json()["has_draft"] is True

    pub = client.get("/public/customizer").json()
    assert pub["theme"]["preset"] == "heritage"

    # Preview link token exposes draft
    prev_url = client.post("/site/texts/preview-link", headers=owner_headers).json()[
        "url"
    ]
    token = prev_url.split("t=")[-1]
    prev = client.get(f"/public/customizer?preview={token}").json()
    assert prev["theme"]["preset"] == "monochrome"
    assert prev["theme"]["accent_color"] == "#BF830B"
    assert prev["sections"][0]["enabled"] is False

    # 4. Publish makes draft live
    pub_res = client.post("/site/texts/publish", headers=owner_headers)
    assert pub_res.status_code == 200
    live = client.get("/public/customizer").json()
    assert live["theme"]["preset"] == "monochrome"
    assert live["theme"]["show_visitor_counter"] is False


def test_custom_pages_lifecycle_and_validation(client, owner_headers):
    # Whitespace-only title must fail with 422
    bad = client.put(
        "/site/pages",
        headers=owner_headers,
        json={"pages": [{"slug": "empty", "title": "   ", "body": "Hi"}]},
    )
    assert bad.status_code == 422

    # Save one published and one draft page
    res = client.put(
        "/site/pages",
        headers=owner_headers,
        json={
            "pages": [
                {
                    "slug": "Teak-Care",
                    "title": "Teak Care Guide",
                    "subtitle": "Keep wood glowing",
                    "body": "Wipe weekly with a dry cloth.",
                    "published": True,
                    "show_in_nav": True,
                },
                {
                    "slug": "hidden-draft",
                    "title": "Hidden Draft",
                    "body": "Not ready yet",
                    "published": False,
                    "show_in_nav": False,
                },
            ]
        },
    )
    assert res.status_code == 200

    pub_list = client.get("/public/pages").json()
    assert [p["slug"] for p in pub_list] == ["teak-care"]

    # Case-insensitive public lookup works for published, 404 for draft
    assert client.get("/public/pages/TEAK-CARE").status_code == 200
    assert client.get("/public/pages/hidden-draft").status_code == 404


def test_promo_codes_validation_and_edge_cases(client, owner_headers):
    yesterday = (today_india() - timedelta(days=1)).isoformat()
    tomorrow = (today_india() + timedelta(days=1)).isoformat()

    res = client.put(
        "/site/promos",
        headers=owner_headers,
        json={
            "promos": [
                {
                    "code": "heritage10",
                    "discount_type": "percent",
                    "value": 10,
                    "min_order": 5000,
                    "expires_on": tomorrow,
                    "enabled": True,
                },
                {
                    "code": "FLAT500",
                    "discount_type": "flat",
                    "value": 500,
                    "min_order": 0,
                    "enabled": True,
                },
                {
                    "code": "OLD10",
                    "discount_type": "percent",
                    "value": 10,
                    "min_order": 0,
                    "expires_on": yesterday,
                    "enabled": True,
                },
            ]
        },
    )
    assert res.status_code == 200

    # Invalid payload returns 422, never 500
    assert client.post("/public/promos/validate", json={}).status_code == 422
    assert (
        client.post(
            "/public/promos/validate", json={"code": "HERITAGE10", "order_total": -5}
        ).status_code
        == 422
    )

    # Below minimum order
    low = client.post(
        "/public/promos/validate", json={"code": "HERITAGE10", "order_total": 2000}
    ).json()
    assert low["valid"] is False

    # Valid percentage promo
    ok = client.post(
        "/public/promos/validate", json={"code": "heritage10", "order_total": 10000}
    ).json()
    assert ok["valid"] is True
    assert ok["discount_amount"] == 1000.0

    # Flat promo capped at order total
    capped = client.post(
        "/public/promos/validate", json={"code": "FLAT500", "order_total": 300}
    ).json()
    assert capped["valid"] is True
    assert capped["discount_amount"] == 300.0

    # Expired promo rejected
    exp = client.post(
        "/public/promos/validate", json={"code": "OLD10", "order_total": 5000}
    ).json()
    assert exp["valid"] is False

    # Disabling promo plugin blocks validation
    client.put(
        "/site/plugins",
        headers=owner_headers,
        json={
            "enable_custom_orders": True,
            "enable_reviews": True,
            "enable_whatsapp_button": True,
            "enable_promo_codes": False,
            "webhook_url": "https://hooks.example.com/vriksha",
            "notify_on_enquiry": True,
            "notify_on_order": True,
        },
    )
    disabled = client.post(
        "/public/promos/validate", json={"code": "FLAT500", "order_total": 1000}
    ).json()
    assert disabled["valid"] is False

    # Public plugins never leak webhook_url
    pub_plugins = client.get("/public/plugins").json()
    assert "webhook_url" not in pub_plugins
    assert pub_plugins["enable_promo_codes"] is False


def test_form_fields_and_plugins_validation(client, owner_headers):
    # Select field without options must fail with 422
    bad_field = client.put(
        "/site/form-fields",
        headers=owner_headers,
        json={
            "fields": [
                {
                    "id": "wood",
                    "label": "Wood",
                    "field_type": "select",
                    "options": [],
                    "enabled": True,
                }
            ]
        },
    )
    assert bad_field.status_code == 422

    # Valid fields: enabled shown publicly, disabled hidden
    ok = client.put(
        "/site/form-fields",
        headers=owner_headers,
        json={
            "fields": [
                {
                    "id": "pincode",
                    "label": "Delivery pincode",
                    "field_type": "text",
                    "required": True,
                    "options": [],
                    "enabled": True,
                },
                {
                    "id": "internal",
                    "label": "Hidden field",
                    "field_type": "text",
                    "required": False,
                    "options": [],
                    "enabled": False,
                },
            ]
        },
    )
    assert ok.status_code == 200
    pub_fields = client.get("/public/form-fields").json()
    assert [f["id"] for f in pub_fields] == ["pincode"]

    # Non-HTTPS webhook rejected with 422
    bad_hook = client.put(
        "/site/plugins",
        headers=owner_headers,
        json={
            "enable_custom_orders": True,
            "enable_reviews": True,
            "enable_whatsapp_button": True,
            "enable_promo_codes": True,
            "webhook_url": "http://insecure.example.com/hook",
            "notify_on_enquiry": True,
            "notify_on_order": True,
        },
    )
    assert bad_hook.status_code == 422
