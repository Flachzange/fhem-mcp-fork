import json
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import pytest

from fhem_mcp.server import FhemMcpServer
from fhem_mcp.stdio_server import StdioMcpServer


def row(name="ExampleSensor", readings=None):
    if readings is None:
        readings = {"arbitraryReading": "004.20", "state": "", "optional": None}
    return {"Name": name, "Internals": {"TYPE": "dummy", "DEF": "private definition"},
            "Attributes": {"alias": "Example", "room": "Sample", "custom": "private attribute"},
            "Readings": {k: {"Value": v, "Time": "2026-01-01 00:00:00"} for k, v in readings.items()},
            "PossibleSets": "on off", "PossibleAttrs": "attrList"}


def payload(*rows):
    return json.dumps({"Results": list(rows), "totalResultsReturned": len(rows)})


def server():
    return FhemMcpServer(Path("tests/fixtures"), active_runtime_base_url="http://fhem.invalid/fhem")


def test_compact_fresh_exact_and_selected():
    s = server()
    raw = payload(row("ExampleSensor"), row("ExampleSensor2"))
    with patch.object(s, "_fetch_fwcsrf_http_no_redirects", return_value="token"), \
         patch.object(s, "_http_get_text_no_redirects", return_value=raw) as request:
        result = s.get_live_device_compact("ExampleSensor", ["arbitraryReading", "state", "optional", "ArbitraryReading"])
        assert result["found"] and result["type"] == "dummy"
        assert result["readings"] == {
            "arbitraryReading": {"value": "004.20", "fhem_updated_at": "2026-01-01 00:00:00"},
            "state": {"value": "", "fhem_updated_at": "2026-01-01 00:00:00"},
            "optional": {"value": None, "fhem_updated_at": "2026-01-01 00:00:00"}}
        assert result["missing_readings"] == ["ArbitraryReading"]
        assert result["metadata"] == {"alias": "Example", "room": "Sample"}
        assert not any(x in json.dumps(result) for x in ("private definition", "private attribute", "PossibleSets", "PossibleAttrs"))
        assert parse_qs(urlparse(request.call_args.args[0]).query) == {
            "cmd": ["jsonlist2 ExampleSensor"], "XHR": ["1"], "fwcsrf": ["token"]}
        assert request.call_args.kwargs["max_bytes"] == 32 * 1024 * 1024
        s.get_live_device_compact("ExampleSensor")
        assert request.call_count == 2


def test_missing_exact_identity_and_empty_device():
    s = server()
    with patch.object(s, "_fetch_bound_jsonlist2", return_value=payload(row("ExampleSensor2"))):
        assert not s.get_live_device_compact("ExampleSensor")["found"]
    with patch.object(s, "_fetch_bound_jsonlist2", return_value=payload(row(readings={}))):
        result = s.get_live_device_compact("ExampleSensor")
        assert result["found"] and result["reading_count"] == 0 and result["readings"] == {}


def test_pagination_and_budget_with_unicode():
    s = server()
    readings = {f"reading{i:03d}": "ä" * 2000 for i in range(110)}
    with patch.object(s, "_fetch_bound_jsonlist2", return_value=payload(row(readings=readings))):
        cursor = None
        seen = set()
        while True:
            result = s.get_live_device_compact("ExampleSensor", limit=100, cursor=cursor)
            assert len(json.dumps(result, ensure_ascii=False).encode()) <= 12000
            assert result["count"] > 0
            assert not seen.intersection(result["readings"])
            seen.update(result["readings"])
            assert result["omitted_reading_count"] == 110 - result["count"]
            assert result["remaining_selected_count"] == 110 - len(seen)
            assert all(v["value_chars"] == 2000 for v in result["truncated_readings"].values())
            assert all(len(v["value"]) == 1024 for v in result["readings"].values())
            cursor = result["next_cursor"]
            if cursor is None:
                assert not result["truncated"]
                break
        assert seen == set(readings)


def test_cursor_selection_and_changed_inventory():
    s = server()
    with patch.object(s, "_fetch_bound_jsonlist2", return_value=payload(row())):
        first = s.get_live_device_compact("ExampleSensor", limit=1)
        cursor = first["next_cursor"]
        assert cursor
        with pytest.raises(ValueError, match="stale cursor"):
            s.get_live_device_compact("ExampleSensor", ["state"], cursor=cursor)
    with patch.object(s, "_fetch_bound_jsonlist2", return_value=payload(row(readings={"new": "1"}))):
        with pytest.raises(ValueError, match="stale cursor"):
            s.get_live_device_compact("ExampleSensor", cursor=cursor)


@pytest.mark.parametrize("name", ["", "a;shutdown", "TYPE=dummy", "a.*", " a", "a b"])
def test_unsafe_device_name_is_rejected_before_http(name):
    s = server()
    with patch.object(s, "_fetch_bound_jsonlist2") as fetch:
        with pytest.raises(ValueError):
            s.get_live_device_compact(name)
        fetch.assert_not_called()


def test_reading_names_never_reach_fhem_command_and_bounds():
    s = server()
    with patch.object(s, "_fetch_bound_jsonlist2", return_value=payload(row())) as fetch:
        result = s.get_live_device_compact("ExampleSensor", ["x;shutdown"])
        assert result["missing_readings"] == ["x;shutdown"]
        fetch.assert_called_once_with("ExampleSensor")
        with pytest.raises(ValueError):
            s.get_live_device_compact("ExampleSensor", ["x" * 257])
        with pytest.raises(ValueError):
            s.get_live_device_compact("ExampleSensor", limit=201)
        assert fetch.call_count == 1


def test_dispatch_schema_and_legacy_unchanged():
    stdio = StdioMcpServer(config_root=Path("tests/fixtures"))
    schemas = {t["name"]: t["inputSchema"] for t in stdio._tools()}
    assert schemas["get_live_device_compact"]["required"] == ["device_name"]
    assert "base_url" not in schemas["get_live_device_compact"]["properties"]
    assert "base_url" in schemas["get_live_device_http"]["properties"]
    device = row(readings={"example": "2026-01-01 09:15:00", "untimed": ""})
    del device["Readings"]["untimed"]["Time"]
    with patch.object(stdio.backend, "_fetch_bound_jsonlist2", return_value=payload(device)):
        result = stdio._handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "get_live_device_compact", "arguments": {"device_name": "ExampleSensor"}}})
        details = json.loads(result["result"]["content"][0]["text"])
        assert "reading_value_format" not in details
        assert details["readings"] == {
            "example": {"value": "2026-01-01 09:15:00", "fhem_updated_at": "2026-01-01 00:00:00"},
            "untimed": {"value": "", "fhem_updated_at": None},
        }
    with pytest.raises(ValueError, match="active-runtime-base-url"):
        stdio.backend.get_live_device_compact("ExampleSensor")


def test_attribute_view_reconstructs_values_and_reports_missing_names():
    s = server()
    device = row()
    value = "🌡" * 4200
    device["Attributes"].update(custom=value, disable="1", empty="")
    with patch.object(s, "_fetch_bound_jsonlist2", return_value=payload(device)):
        assert s.get_live_device_compact("ExampleSensor")["metadata"]["disable"] == "1"
        result = s.get_live_device_compact("ExampleSensor", attribute_names=[])
        assert result["attribute_count"] == result["selected_attribute_count"] == 5
        seen = ""
        cursor = None
        while True:
            page = s.get_live_device_compact("ExampleSensor", attribute_names=["custom", "Missing"],
                                             cursor=cursor, limit=2)
            assert page["missing_attributes"] == ["Missing"]
            assert len(json.dumps(page, ensure_ascii=False).encode()) <= 12000
            for chunk in page["attributes"]:
                assert chunk["offset"] == len(seen) and chunk["length"] == len(value)
                seen += chunk["value"]
            cursor = page["next_cursor"]
            if cursor is None:
                break
        assert seen == value
        with pytest.raises(ValueError):
            s.get_live_device_compact("ExampleSensor", ["state"], attribute_names=[])


def test_disabled_filter_precedes_limit_and_facets():
    s = server()
    rows = [row("A"), row("B"), row("C")]
    rows[0]["Attributes"].update(disable="1", room="DisabledOnly")
    rows[1]["Attributes"]["disable"] = "0"
    with patch.object(s, "_fetch_bound_jsonlist2", return_value=payload(*rows)):
        result = s.search_live_devices(limit=1)
        assert result["matches"][0]["name"] == "B"
        assert result["total_matches"] == 2 and result["scanned_devices"] == 3
        assert s.search_live_devices(facet="room")["entries"] == [["Sample", 2]]
        diagnostic = s.search_live_devices(include_disabled=True, format="compact", limit=1)
        first = dict(zip(diagnostic["columns"], diagnostic["devices"][0], strict=True))
        assert diagnostic["total_matches"] == 3 and first["name"] == "A" and first["disable"] == "1"
        with pytest.raises(ValueError, match="stale cursor"):
            s.search_live_devices(cursor=result["next_cursor"], include_disabled=True)
