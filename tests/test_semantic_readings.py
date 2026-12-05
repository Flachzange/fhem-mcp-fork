import json
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import parse_qs, urlparse
from pathlib import Path

import pytest

from fhem_mcp.__main__ import _build_parser
from fhem_mcp.server import FhemMcpServer
from fhem_mcp.stdio_server import StdioMcpServer


def page(offset=0, limit=10, total=1):
    points = [
        {"device": f"Fixture{i}", "type": "BDKM",
         "attributes": {"room": "Wärme", "disable": "0"},
         "point": {"reading": "Probe", "property": "temperature",
                   "subject": "domesticHotWater", "role": "measurement",
                   "source": "bdkm", "sourceResource": "/dhwCircuits/dhw1/actualTemp",
                   "status": "partial", "unit": "C"}}
        for i in range(offset, min(offset + limit, total))
    ]
    result = {"schemaVersion": 1, "profile": "bdkm", "totalMatches": total,
              "returned": len(points), "offset": offset, "limit": limit, "matches": points}
    if offset + len(points) < total:
        result["nextOffset"] = offset + len(points)
    return result


@contextmanager
def endpoint(*, target_type="SemanticLayer", target_name="Metadata", search_body=None,
             redirect_at=None, total=1):
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            query = parse_qs(urlparse(self.path).query)
            calls.append(query)
            cmd = query.get("cmd", [""])[0]
            stage = "token" if not cmd else ("identity" if cmd.startswith("jsonlist2 ") else "search")
            if stage == redirect_at:
                self.send_response(302)
                self.send_header("Location", "/redirected")
                self.end_headers()
                return
            if stage == "token":
                body = ""
            elif stage == "identity":
                body = json.dumps({"Results": [{"Name": target_name, "Internals": {"TYPE": target_type}}]})
            else:
                args = dict(token.split("=", 1) for token in cmd.split()[3:])
                body = search_body if search_body is not None else json.dumps(
                    page(int(args["offset"]), int(args["limit"]), total))
            self.send_response(200)
            self.send_header("X-FHEM-csrfToken", "fixture-csrf")
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))

        def log_message(self, *_):
            pass

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=http.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{http.server_port}/fhem", calls
    finally:
        http.shutdown()
        http.server_close()
        thread.join()


def server(url):
    return FhemMcpServer(Path("tests/fixtures"), active_runtime_base_url=url,
                         semantic_device="Metadata")


def test_fixed_async_request_and_pagination():
    with endpoint(total=2) as (url, calls):
        s = server(url)
        assert not s.enable_get and not s.enable_set
        first = s.search_semantic_readings(property="temperature", subject="domesticHotWater",
                                           role="measurement", device_type="BDKM",
                                           room="Wärme", limit=1)
        assert first == page(limit=1, total=2)
        assert calls == [
            {"XHR": ["1"]},
            {"cmd": ["jsonlist2 Metadata"], "XHR": ["1"], "fwcsrf": ["fixture-csrf"]},
            {"cmd": ["get Metadata search property=temperature subject=domesticHotWater role=measurement type=BDKM room=Wärme offset=0 limit=1"],
             "XHR": ["1"], "asyncCmd": ["1"], "fwcsrf": ["fixture-csrf"]},
        ]
        last = s.search_semantic_readings(property="temperature", limit=1, offset=first["nextOffset"])
        assert last == page(offset=1, limit=1, total=2)
        assert "nextOffset" not in last
        assert s.search_semantic_readings(property="temperature", offset=9) == page(offset=9, total=2)


def test_opt_in_and_cli():
    plain = StdioMcpServer(Path("tests/fixtures"))
    assert "search_semantic_readings" not in {t["name"] for t in plain._tools()}
    with pytest.raises(ValueError, match="disabled"):
        plain.backend.search_semantic_readings(property="temperature")
    with pytest.raises(ValueError, match="requires"):
        FhemMcpServer(Path("tests/fixtures"), semantic_device="Metadata")
    with pytest.raises(ValueError, match="literal"):
        FhemMcpServer(Path("tests/fixtures"), active_runtime_base_url="http://example.test/fhem",
                      semantic_device="Metadata;set Lamp on")
    args = _build_parser().parse_args(["--config-root", "tests/fixtures",
        "--active-runtime-base-url", "http://example.test/fhem",
        "--semantic-device", "Metadata", "mcp-stdio"])
    assert args.semantic_device == "Metadata"
    assert not args.enable_get and not args.enable_set


@pytest.mark.parametrize("kwargs", [
    {}, {"room": "Wärme"}, {"property": "temperature;set Lamp on"},
    {"subject": "abc\nget"}, {"role": "{Perl}"},
    {"property": "temperature", "room": "Room role=setpoint"},
    {"property": "temperature", "room": "A;shutdown"},
    {"property": "temperature", "limit": 51},
    {"property": "temperature", "offset": -1},
    {"property": "temperature", "limit": True},
])
def test_bad_arguments_never_contact_fhem(kwargs):
    with endpoint() as (url, calls):
        with pytest.raises(ValueError):
            server(url).search_semantic_readings(**kwargs)
        assert not calls


@pytest.mark.parametrize("kwargs", [{"target_type": "dummy"}, {"target_name": "Other"}])
def test_wrong_target_never_sends_get(kwargs):
    with endpoint(**kwargs) as (url, calls):
        with pytest.raises(ValueError, match="wrong TYPE"):
            server(url).search_semantic_readings(property="temperature")
        assert len(calls) == 2


@pytest.mark.parametrize("stage", ["token", "identity", "search"])
def test_redirects_rejected(stage):
    with endpoint(redirect_at=stage) as (url, calls):
        with pytest.raises(OSError):
            server(url).search_semantic_readings(property="temperature")
        assert len(calls) == {"token": 1, "identity": 2, "search": 3}[stage]


@pytest.mark.parametrize("body", [
    "SemanticLayer requires unrestricted device authorization",
    "Unknown argument search", "<html>error</html>",
    json.dumps({"schemaVersion": 2, "matches": []}),
    json.dumps({**page(), "returned": 0}),
    json.dumps({**page(), "nextOffset": 1}),
    json.dumps({**page(), "matches": [{"device": "A", "point": {}}]}),
    json.dumps({**page(), "extra": "x" * 65536}),
])
def test_errors_are_not_empty_success(body):
    with endpoint(search_body=body) as (url, calls):
        with pytest.raises(ValueError):
            server(url).search_semantic_readings(property="temperature")


def test_stdio_tool_schema_and_result():
    with endpoint() as (url, calls):
        stdio = StdioMcpServer(Path("tests/fixtures"), active_runtime_base_url=url,
                               semantic_device="Metadata")
        tools = {t["name"]: t["inputSchema"] for t in stdio._tools()}
        props = tools["search_semantic_readings"]["properties"]
        assert set(props) == {"property", "subject", "role", "device_type", "room", "offset", "limit"}
        assert "search_live_devices" in tools and "get_live_device_compact" in tools

        def call(arguments):
            return stdio._handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "search_semantic_readings", "arguments": arguments}})

        for bad in [{"property": "temperature", "device_name": "Other"},
                    {"property": "temperature", "base_url": "http://other.test/fhem"},
                    {"property": "temperature;shutdown"}]:
            assert "error" in call(bad)
        assert not calls
        result = call({"property": "temperature"})
        assert json.loads(result["result"]["content"][0]["text"]) == page()
