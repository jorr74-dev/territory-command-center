from __future__ import annotations

import json

import pytest

from territory_command_center.competitor_refresh import (
    COMPETITOR_SCOPE,
    COMPETITOR_SEARCH_ANCHORS,
    DEFAULT_MINIMUM_SOURCE_COUNTS,
    FUENTE_FEED_URL,
    PADRON_FEED_URL,
    ROCKY_LOCATOR_URL,
    _SafeRedirectHandler,
    load_competitor_cache,
    parse_rocky_payload,
    parse_superstore_payload,
    refresh_arizona_evidence,
    refresh_competitor_evidence,
)


def test_first_party_locator_payloads_keep_az_ca_co_and_drop_nevada():
    superstore = {
        "item": [
            {
                "storeId": "az-1",
                "location": "Arizona Shop",
                "address": "100 Main St  Phoenix,  AZ 85001",
                "latitude": "33.45",
                "longitude": "-112.07",
            },
            {
                "storeId": "ca-1",
                "location": "California Shop",
                "address": "200 Main St  San Diego,  CA 92101",
                "latitude": "32.71",
                "longitude": "-117.16",
            },
            {
                "storeId": "co-1",
                "location": "Colorado Shop",
                "address": "300 Main St  Denver,  CO 80202",
                "latitude": "39.74",
                "longitude": "-104.99",
            },
            {
                "storeId": "nv-1",
                "location": "Nevada Shop",
                "address": "400 Main St  Las Vegas,  NV 89101",
                "latitude": "36.17",
                "longitude": "-115.14",
            },
        ]
    }
    rocky = {
        "success": True,
        "response": [
            {
                "id": "rp-1",
                "name": "Rocky Shop - AZ",
                "address": "300 Main St.",
                "address2": "Suite 4",
                "city": "Tucson",
                "state": "AZ",
                "zip": "85701",
                "lat": "32.22",
                "lng": "-110.97",
            },
            {
                "id": "rp-ca",
                "name": "Rocky Shop - CA",
                "address": "500 Main St.",
                "city": "San Jose",
                "state": "CA",
                "zip": "95113",
                "lat": "37.34",
                "lng": "-121.89",
            },
            {
                "id": "rp-co",
                "name": "Rocky Shop - CO",
                "address": "600 Main St.",
                "city": "Denver",
                "state": "CO",
                "zip": "80202",
                "lat": "39.74",
                "lng": "-104.99",
            },
            {
                "id": "rp-nv",
                "name": "Nevada Shop",
                "address": "400 Main St.",
                "city": "Las Vegas",
                "state": "NV",
                "lat": "36.17",
                "lng": "-115.14",
            },
        ],
    }

    padron_rows = parse_superstore_payload(
        superstore,
        brand="Padron",
        source_url="https://padron.example/locator",
        observed_at="2026-08-29T15:00:00-07:00",
    )
    rocky_rows = parse_rocky_payload(
        rocky,
        source_url="https://rocky.example/locator",
        observed_at="2026-08-29T15:00:00-07:00",
    )

    assert [row["source_id"] for row in padron_rows] == ["az-1", "ca-1", "co-1"]
    assert [row["state"] for row in padron_rows] == ["AZ", "CA", "CO"]
    assert padron_rows[1]["city"] == "San Diego"
    assert padron_rows[2]["city"] == "Denver"
    assert [row["source_id"] for row in rocky_rows] == ["rp-1", "rp-ca", "rp-co"]
    assert [row["state"] for row in rocky_rows] == ["AZ", "CA", "CO"]
    assert rocky_rows[0] == {
        "brand": "Rocky Patel",
        "store_name": "Rocky Shop - AZ",
        "address": "300 Main St. Suite 4",
        "city": "Tucson",
        "state": "AZ",
        "zip": "85701",
        "latitude": 32.22,
        "longitude": -110.97,
        "source_id": "rp-1",
        "source_url": "https://rocky.example/locator",
        "observed_at": "2026-08-29T15:00:00-07:00",
    }


def test_refresh_combines_three_first_party_sources_deduplicates_rocky_anchor_results_and_writes_cache(tmp_path):
    superstore_payloads = {
        PADRON_FEED_URL: {
            "item": [{"storeId": "p1", "location": "Shared Shop", "address": "100 Main St  Phoenix,  AZ 85001", "latitude": "33.45", "longitude": "-112.07"}]
        },
        FUENTE_FEED_URL: {
            "item": [{"storeId": "f1", "location": "Shared Shop Cigars", "address": "100 N Main Street  Phoenix,  AZ 85001", "latitude": "33.4501", "longitude": "-112.0701"}]
        },
    }
    rocky_payload = {
        "success": True,
        "response": [{"id": "r1", "name": "Shared Shop - AZ", "address": "100 Main St", "city": "Phoenix", "state": "AZ", "zip": "85001", "lat": "33.4502", "lng": "-112.0702"}],
    }
    rocky_config = {
        "ajaxurl": "https://www.rockypatel.com/wp-admin/admin-ajax.php",
        "nonce": "public-nonce",
        "options": {"initial_radius": "50"},
    }
    posted_payloads = []

    def get_json(url):
        return superstore_payloads[url]

    def get_text(url):
        assert url == ROCKY_LOCATOR_URL
        return "<script>slplus = " + json.dumps(rocky_config) + ";</script>"

    def post_form(url, payload, referer):
        assert url == rocky_config["ajaxurl"]
        assert referer == ROCKY_LOCATOR_URL
        posted_payloads.append(payload)
        return rocky_payload

    cache_path = tmp_path / "competitor_evidence.json"
    evidence, metadata = refresh_competitor_evidence(
        cache_path,
        observed_at="2026-08-29T15:30:00-07:00",
        get_json=get_json,
        get_text=get_text,
        post_form=post_form,
        minimum_source_counts={"Padron": 1, "Arturo Fuente": 1, "Rocky Patel": 1},
    )

    posted_addresses = {payload["address"] for payload in posted_payloads}
    assert len(posted_payloads) == len(COMPETITOR_SEARCH_ANCHORS)
    assert {"Phoenix, AZ", "San Diego, CA", "Irvine, CA", "San Jose, CA", "Denver, CO", "Colorado Springs, CO"} <= posted_addresses
    assert len(evidence) == 3
    assert evidence["brand"].value_counts().to_dict() == {"Padron": 1, "Arturo Fuente": 1, "Rocky Patel": 1}
    assert metadata["source_counts"] == {"Padron": 1, "Arturo Fuente": 1, "Rocky Patel": 1}
    assert metadata["scope"] == "AZ + CA + CO"
    assert metadata["scope"] == COMPETITOR_SCOPE
    loaded, loaded_metadata = load_competitor_cache(cache_path)
    assert loaded.to_dict("records") == evidence.to_dict("records")
    assert loaded_metadata == metadata


def test_refresh_arizona_evidence_is_the_production_competitor_refresh():
    assert refresh_arizona_evidence is refresh_competitor_evidence


def test_default_source_minimums_cannot_pass_on_last_arizona_only_snapshot():
    arizona_only = {"Padron": 14, "Arturo Fuente": 43, "Rocky Patel": 38}
    for brand, prior in arizona_only.items():
        assert DEFAULT_MINIMUM_SOURCE_COUNTS[brand] > prior


def test_superstore_parser_accepts_multiline_address_layout():
    rows = parse_superstore_payload(
        {
            "item": [
                {
                    "storeId": "az-newline",
                    "location": "Newline Shop",
                    "address": "100 Main St\nPhoenix, AZ 85001",
                    "latitude": "33.45",
                    "longitude": "-112.07",
                },
                {
                    "storeId": "ca-newline",
                    "location": "CA Newline Shop",
                    "address": "200 Main St\nSan Diego, CA 92101",
                    "latitude": "32.71",
                    "longitude": "-117.16",
                },
                {
                    "storeId": "co-newline",
                    "location": "CO Newline Shop",
                    "address": "300 Main St\nDenver, CO 80202",
                    "latitude": "39.74",
                    "longitude": "-104.99",
                },
            ]
        },
        brand="Padron",
        source_url="https://padron.example/locator",
        observed_at="2026-08-29T15:00:00-07:00",
    )

    assert [(row["source_id"], row["city"], row["state"], row["zip"]) for row in rows] == [
        ("az-newline", "Phoenix", "AZ", "85001"),
        ("ca-newline", "San Diego", "CA", "92101"),
        ("co-newline", "Denver", "CO", "80202"),
    ]
    assert rows[0]["address"] == "100 Main St"


def test_refresh_rejects_remote_ajax_url_outside_rocky_patel_host(tmp_path):
    def get_json(_url):
        return {"item": []}

    def get_text(_url):
        return '<script>slplus = {"ajaxurl":"http://127.0.0.1/private","nonce":"x","options":{}};</script>'

    def post_form(_url, _payload, _referer):
        raise AssertionError("Untrusted ajaxurl must be rejected before POST")

    with pytest.raises(ValueError, match="Rocky Patel"):
        refresh_arizona_evidence(
            tmp_path / "cache.json",
            observed_at="2026-08-29T15:30:00-07:00",
            get_json=get_json,
            get_text=get_text,
            post_form=post_form,
        )


def test_redirect_handler_rejects_disallowed_target_before_following_it():
    handler = _SafeRedirectHandler({"www.rockypatel.com"})

    with pytest.raises(ValueError, match="redirect target"):
        handler.redirect_request(None, None, 302, "Found", {}, "http://127.0.0.1/private")


def test_semantically_empty_refresh_preserves_last_good_cache(tmp_path):
    cache_path = tmp_path / "cache.json"
    original = {
        "metadata": {
            "observed_at": "2026-08-22T12:00:00-07:00",
            "source_counts": {"Padron": 14, "Arturo Fuente": 43, "Rocky Patel": 38},
        },
        "evidence": [{"brand": "Padron", "source_id": "old"}],
    }
    cache_path.write_text(json.dumps(original), encoding="utf-8")
    before = cache_path.read_bytes()

    def get_json(_url):
        return {"item": []}

    def get_text(_url):
        return '<script>slplus = {"ajaxurl":"https://www.rockypatel.com/wp-admin/admin-ajax.php","nonce":"x","options":{}};</script>'

    def post_form(_url, _payload, _referer):
        return {"success": True, "response": []}

    with pytest.raises(ValueError, match="completeness"):
        refresh_arizona_evidence(
            cache_path,
            observed_at="2026-08-29T15:30:00-07:00",
            get_json=get_json,
            get_text=get_text,
            post_form=post_form,
            minimum_source_counts={"Padron": 1, "Arturo Fuente": 1, "Rocky Patel": 1},
        )

    assert cache_path.read_bytes() == before


def test_locator_rows_require_source_ids_and_valid_coordinate_ranges():
    with pytest.raises(ValueError, match="source ID"):
        parse_superstore_payload(
            {"item": [{"storeId": "", "location": "Shop", "address": "1 Main St  Phoenix, AZ 85001", "latitude": "33.4", "longitude": "-112.0"}]},
            brand="Padron",
            source_url="https://padron.example/locator",
            observed_at="2026-08-29T15:00:00-07:00",
        )
    with pytest.raises(ValueError, match="latitude"):
        parse_superstore_payload(
            {"item": [{"storeId": "bad-lat", "location": "Shop", "address": "1 Main St  Phoenix, AZ 85001", "latitude": "133.4", "longitude": "-112.0"}]},
            brand="Padron",
            source_url="https://padron.example/locator",
            observed_at="2026-08-29T15:00:00-07:00",
        )
