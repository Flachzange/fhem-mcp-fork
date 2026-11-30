import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from unittest.mock import patch

import pytest

from fhem_mcp.live_discovery import LiveDiscovery, Inventory
from fhem_mcp.server import FhemMcpServer
from fhem_mcp.stdio_server import StdioMcpServer


def device(name, type_, readings=None, **attrs):
    return {"Name": name, "Internals": {"TYPE": type_, "DEF": "not part of search"},
            "Attributes": attrs, "Readings": {
                k: {"Value": v, "Time": "2026-01-01 00:00:00"} for k, v in (readings or {}).items()},
            "PossibleSets": "not part of search"}


ROWS = [
    device("SVG_Weather_Wind", "SVG", room="Weather"),
    device("WeatherStation", "MQTT2_DEVICE", {"windDirection": "270", "windSpeed": "2"}, room="Weather"),
    device("Boiler", "BDKM", {"WaterTemp": "27.5", "temperature": "20.1"}, room="Heating,HotWater"),
    device("PetFlap", "dummy", {"last_seen": "upstairs"}, alias="Tikki"),
    device("WindowA", "EnOcean", {"contactState": "open"}, room="Basement", group="Windows"),
    device("WindowB", "MATTERDevice", {"contact": "closed"}, room="Basement", group="Windows"),
    device("ComputedContact", "DOIF", {"contact": "closed"}, room="Basement"),
]


def payload(rows=ROWS):
    return json.dumps({"Arg": ".*", "Results": rows, "totalResultsReturned": len(rows)})


def discovery():
    return LiveDiscovery(lambda: payload())


def test_reading_evidence_beats_visualization():
    result = discovery().search("wind")
    assert [x["name"] for x in result["matches"]] == ["WeatherStation", "SVG_Weather_Wind"]
    assert result["matches"][0]["matched_readings"]["windDirection"][0] == "270"
    assert result["matches"][1]["matched_readings"] == {}
    assert discovery().search("wind direction")["matches"][0]["name"] == "WeatherStation"


def test_reading_name_and_exact_alias():
    result = discovery().search("WaterTemp")
    assert result["matches"][0]["matched_readings"] == {"WaterTemp": ["27.5", "2026-01-01 00:00:00"]}
    cat = discovery().search("Tikki")["matches"][0]
    assert cat["name"] == "PetFlap" and cat["reading_names"] == ["last_seen"]
    assert "metadata:alias" in cat["match_evidence"]


def test_token_boundaries_and_normalized_exact_identifiers():
    rows = [
        device("WindowA", "dummy", {"temperature": "20"}),
        device("Weather", "dummy", {"windDirection": "270", "wind": "W"}),
        device("Boiler", "dummy", {"WaterTemp": "27.5", "temp": "20", "temperature": "21"}),
        device("A_B", "dummy"),
        device("AB", "dummy"),
    ]
    service = LiveDiscovery(lambda: payload(rows))
    assert [m["name"] for m in service.search("wind")["matches"]] == ["Weather"]
    assert service.search(reading="wind")["total_matches"] == 1
    assert set(service.search("watertemp")["matches"][0]["matched_readings"]) == {"WaterTemp"}
    assert set(service.search("WaterTemp")["matches"][0]["matched_readings"]) == {"WaterTemp"}
    assert service.search("AB")["matches"][0]["name"] == "AB"
    assert service.search("wind_direction")["matches"][0]["matched_readings"] == {
        "windDirection": ["270", "2026-01-01 00:00:00"]}


@pytest.mark.parametrize("stored,search", [
    ("Kueche", "Küche"), ("Küche", "Kueche"),
    ("Kueche", "Ku\u0308che"), ("Ku\u0308che", "KUECHE"),
    ("Öl", "Oel"), ("Waerme", "WÄRME"), ("Straße", "Strasse"),
])
def test_umlaut_equivalence_across_selectors(stored, search):
    row = device(f"Sensor_{stored}", f"Typ{stored}", {f"wert{stored}": "grün"},
                 room=f"Licht,{stored}", group=stored, alias=f"Mein {stored}")
    service = LiveDiscovery(lambda: payload([row]))
    result = service.search(query=search, room=search, group=search,
                            reading="wert" + search, device_type="Typ" + search)
    hit, = result["matches"]
    assert hit["name"] == row["Name"]
    assert hit["room"] == row["Attributes"]["room"]
    assert "metadata:alias" in hit["match_evidence"]
    assert hit["matched_readings"] == {f"wert{stored}": ["grün", "2026-01-01 00:00:00"]}


def test_umlaut_camel_case_and_distinct_device_identities():
    rows = [device("Küche", "dummy"), device("Kueche", "dummy"),
            device("Monitor", "dummy", {"menüÖlStand": "1"})]
    service = LiveDiscovery(lambda: payload(rows))
    for literal, equivalent in [("Küche", "Kueche"), ("Kueche", "Küche")]:
        assert [m["name"] for m in service.search(literal)["matches"]] == [literal, equivalent]
    assert service.search(query="oel", reading="menue stand")["matches"][0]["name"] == "Monitor"
    assert service.search(query="Kuch")["total_matches"] == 0


def test_filters_and_ambiguous_names():
    result = discovery().search(room="Basement", group="Windows", reading="contact")
    assert {x["name"] for x in result["matches"]} == {"WindowA", "WindowB"}
    assert discovery().search(room="Basement", reading="contact")["total_matches"] == 3
    assert discovery().search("WindowA")["matches"][0]["name"] == "WindowA"
    assert discovery().search("Window", device_type="MATTERDevice")["total_matches"] == 1


def test_explicit_reading_filter_ranks_exact_names_first():
    rows = [
        device("A_automated", "DOIF", {"e_sensor_temperature": "20"}, room="Basement"),
        device("Z_sensor", "EnOcean", {"temperature": "20", "humidity": "45"}, room="Basement"),
        device("B_calculated", "DOIF", {"temperature": "21"}, room="Basement"),
    ]
    result = LiveDiscovery(lambda: payload(rows)).search(room="Basement", reading="temperature")
    assert [m["name"] for m in result["matches"]] == ["B_calculated", "Z_sensor", "A_automated"]
    sensor = result["matches"][1]
    assert sensor["reading_names"] == ["temperature"]
    assert sensor["reading_count"] == 2
    assert sensor["omitted_reading_names"] == 1
    assert result["total_matches"] == 3


def test_compact_names_without_losing_identity_discovery():
    rows = [device("Sensor", "dummy", {"temperature": "20", "humidity": "45", "state": "ok"}, alias="RoomSensor")]
    service = LiveDiscovery(lambda: payload(rows))
    exact = service.search("temperature")["matches"][0]
    assert exact["reading_names"] == ["temperature"]
    assert exact["omitted_reading_names"] == 2
    identity = service.search("RoomSensor")["matches"][0]
    assert identity["reading_names"] == ["humidity", "state", "temperature"]
    assert identity["omitted_reading_names"] == 0
    assert identity["matched_readings"] == {}


def test_pagination_and_cache():
    with patch("fhem_mcp.live_discovery.monotonic", return_value=10):
        fetch = lambda: payload()
        with patch("fhem_mcp.live_discovery.Inventory.parse", wraps=Inventory.parse) as parse:
            service = LiveDiscovery(fetch)
            first = service.search("wind", limit=1)
            second = service.search("wind", limit=1, cursor=first["next_cursor"])
            assert first["truncated"] and second["count"] == 1 and not second["truncated"]
            assert second["matches"][0]["name"] == "SVG_Weather_Wind"
            assert parse.call_count == 1
            with pytest.raises(ValueError, match="stale cursor"):
                service.search("Window", cursor=first["next_cursor"])


def test_refresh_failure_never_returns_stale_data():
    calls = iter([payload(), "invalid"])
    service = LiveDiscovery(lambda: next(calls))
    with patch("fhem_mcp.live_discovery.monotonic", return_value=10):
        assert service.search("wind")["total_matches"] == 2
    with patch("fhem_mcp.live_discovery.monotonic", return_value=20):
        with pytest.raises(ValueError, match="invalid JSON"):
            service.search("wind")


def test_explicit_omissions_and_output_bound():
    rows = [device("sensor", "dummy", {f"temperature_{i}": "x" * 2000 for i in range(40)})]
    result = LiveDiscovery(lambda: payload(rows)).search("temperature")
    match = result["matches"][0]
    assert match["matched_reading_count"] == 40
    assert match["omitted_reading_names"] == 32
    assert set(match["reading_names"]) == set(match["matched_readings"])
    assert match["omitted_matched_readings"] == 32
    assert len(match["truncated_reading_values"]) == 8
    assert len(json.dumps(result, ensure_ascii=False).encode()) <= 12000


@pytest.mark.parametrize("raw", [
    "no JSON",
    json.dumps({"Results": [], "totalResultsReturned": 1}),
    payload([ROWS[0], ROWS[0]]),
    payload([{"Name": "sensor", "Readings": {"temperature": "invalid"}}]),
])
def test_invalid_inventory_rejected(raw):
    with pytest.raises(ValueError):
        LiveDiscovery(lambda: raw).search("wind")


def test_fixed_passive_http_command_and_bound_endpoint():
    server = FhemMcpServer(Path("tests/fixtures"), active_runtime_base_url="http://fhem.invalid/fhem")
    with patch.object(server, "_fetch_fwcsrf_http_no_redirects", return_value="token") as csrf, \
         patch.object(server, "_http_get_text_no_redirects", return_value=payload()) as request:
        result = server.search_live_devices("wind")
        assert result["total_matches"] == 2
        csrf.assert_called_once()
        url = request.call_args.args[0]
        assert urlparse(url).hostname == "fhem.invalid"
        assert parse_qs(urlparse(url).query) == {"cmd": ["jsonlist2 .*"], "XHR": ["1"], "fwcsrf": ["token"]}
        assert request.call_args.kwargs["max_bytes"] == 32 * 1024 * 1024
        server.search_live_devices("wind; shutdown")
        assert request.call_count == 1


def test_unconfigured_endpoint_and_mcp_dispatch():
    server = FhemMcpServer(Path("tests/fixtures"))
    with pytest.raises(ValueError, match="active-runtime-base-url"):
        server.search_live_devices("wind")
    stdio = StdioMcpServer(config_root=Path("tests/fixtures"))
    stdio.backend.live_discovery = discovery()
    result = stdio._handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                    "params": {"name": "search_live_devices", "arguments": {"query": "wind"}}})
    assert json.loads(result["result"]["content"][0]["text"])["total_matches"] == 2
    tools = stdio._tools()
    schema = next(t["inputSchema"] for t in tools if t["name"] == "search_live_devices")
    assert not schema.get("required")
    assert "base_url" not in schema["properties"]


def test_exact_metadata_outranks_incidental_reading_and_facets_cover_later_pages():
    rows = [
        device("A_stats", "dummy", {"stat_Garden_counter": "16"}, room="System"),
        device("B_other", "dummy", {"other": "ok"}, room="Garden"),
        device("Z_source", "dummy", {"unusualProperty": "27.5", "other": "x"}, room="Home,Garden"),
    ]
    s = LiveDiscovery(lambda: payload(rows))
    first = s.search("Garden", limit=1)
    assert first["matches"][0]["name"] == "B_other"
    assert first["matches"][0]["match_quality"] == "exact_query_field"
    assert first["total_matches"] == 3 and first["truncated"]
    assert dict(first["facets"]["reading"]["entries"])["unusualProperty"] == 1
    assert dict(first["facets"]["room"]["entries"])["Garden"] == 2
    assert dict(first["facets"]["reading"]["entries"])["other"] == 2
    result = s.search("Garden", reading="unusualProperty")
    assert result["matches"][0]["name"] == "Z_source"
    assert result["matches"][0]["matched_readings"]["unusualProperty"][0] == "27.5"


def test_facet_pages_cover_all_names_without_device_page_bias():
    rows = [device(f"Sensor_{i}", "dummy", {f"unique{i:03}": "x", "common": "y"},
                   room="Area,Area", group="G") for i in range(80)]
    s = LiveDiscovery(lambda: payload(rows))
    first = s.search(room="Area", limit=1)
    preview = first["facets"]["reading"]
    assert preview["distinct"] == 81 and preview["omitted"] > 0
    assert dict(preview["entries"])["common"] == 80
    assert first["facets"]["room"]["entries"] == [["Area", 80]]
    found = {}
    cursor = None
    while True:
        page = s.search(room="Area", facet="reading", limit=13, cursor=cursor)
        assert page["total_matches"] == 80 and page["total_facet_values"] == 81
        assert not set(found).intersection(dict(page["entries"]))
        found.update(page["entries"])
        cursor = page["next_cursor"]
        if cursor is None:
            assert not page["truncated"]
            break
    assert found == {"common": 80, **{f"unique{i:03}": 1 for i in range(80)}}
    with pytest.raises(ValueError, match="stale cursor"):
        s.search(room="Area", facet="reading", cursor=first["next_cursor"])


def test_compact_equivalence_and_format_cursor_binding():
    s = discovery()
    full = s.search("wind")
    compact = s.search("wind", format="compact")
    assert full["facets"] == compact["facets"]
    for original, values in zip(full["matches"], compact["devices"], strict=True):
        row = dict(zip(compact["columns"], values, strict=True))
        assert row["name"] == original["name"]
        assert row["match_evidence"] == original["match_evidence"]
        assert row["match_quality"] == original["match_quality"]
        assert row["matched_readings"] == original["matched_readings"]
        assert (list(row["matched_readings"]) or row["other_reading_names"]) == original["reading_names"]
        assert row["reading_count"] == original["reading_count"]
    assert len(json.dumps(compact, ensure_ascii=False).encode()) < len(json.dumps(full, ensure_ascii=False).encode())
    cursor = s.search("wind", format="compact", limit=1)["next_cursor"]
    assert s.search("wind", format="compact", cursor=cursor)["count"] == 1
    with pytest.raises(ValueError, match="stale cursor"):
        s.search("wind", cursor=cursor)


def test_facets_and_both_formats_respect_byte_budget():
    rows = [device(f"Sensor_{i}", "dummy", {f"property_{i}_{j}": "ä" * 500 for j in range(12)},
                   room="Area") for i in range(60)]
    s = LiveDiscovery(lambda: payload(rows))
    for fmt in ("full", "compact"):
        result = s.search(room="Area", reading="property", format=fmt, limit=50)
        assert 0 < result["count"] < 50 and result["truncated"]
        assert len(json.dumps(result, ensure_ascii=False).encode()) <= 12000
        assert len(json.dumps(result["facets"], ensure_ascii=False).encode()) <= 2000
    page = s.search(room="Area", facet="reading", limit=50)
    assert len(json.dumps(page, ensure_ascii=False).encode()) <= 12000
    assert page["total_facet_values"] == 720


def test_facet_and_compact_mcp_dispatch():
    stdio = StdioMcpServer(config_root=Path("tests/fixtures"))
    stdio.backend.live_discovery = discovery()
    for args, key in [({"format": "compact"}, "devices"), ({"facet": "reading"}, "entries")]:
        response = stdio._handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                           "params": {"name": "search_live_devices", "arguments": args}})
        assert key in json.loads(response["result"]["content"][0]["text"])


def test_device_state_for_direct_identity_searches():
    rows = [
        device("Probe_A", "dummy", {"state": "ready"}),
        device("B", "dummy", {"state": "idle"}, alias="Probe B"),
        device("Monitor", "dummy", {"stat_Probe": "1", "state": "running"}),
        device("Probe_C", "dummy"),
    ]
    service = LiveDiscovery(lambda: payload(rows))
    full = service.search("Probe")["matches"]
    compact = service.search("Probe", format="compact")
    states = {"Probe_A": "ready", "B": "idle"}
    for hit, values in zip(full, compact["devices"], strict=True):
        row = dict(zip(compact["columns"], values, strict=True))
        expected = states.get(hit["name"])
        if expected:
            assert hit["device_state"] == [expected, "2026-01-01 00:00:00"]
            assert hit["matched_readings"] == {}
        else:
            assert "device_state" not in hit
        assert row["device_state"] == hit.get("device_state")
    assert all("device_state" not in hit for hit in service.search("Probe", reading="state")["matches"])
