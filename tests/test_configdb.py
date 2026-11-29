from pathlib import Path
import json

import pytest
import pymysql

from fhem_mcp.configdb import ConfigDB, SNAPSHOT_SQL, MAX_ROWS
from fhem_mcp.server import FhemMcpServer
from fhem_mcp.stdio_server import StdioMcpServer


ROWS = [
    ("define", "Buderus", "BDKM", "host", 0, "current"),
    ("attr", "Buderus", "room", "Heizung,Warmwasser", 1, "current"),
    ("attr", "Buderus", "comment", "first\nsecond;;", 2, "current"),
    ("define", "cat", "dummy", None, 3, "current"),
    ("attr", "cat", "alias", "Tikki", 4, "current"),
    ("attr", "cat", "group", "Pets", 5, "current"),
    ("attr", "global", "verbose", "3", 6, "current"),
    ("#created", "now", None, None, 7, "current"),
]


class Cursor:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []
        self.closed = False

    def execute(self, sql, args=None):
        self.calls.append((sql, args))

    def __iter__(self):
        return iter(self.rows)

    def close(self):
        self.closed = True


class Connection:
    def __init__(self, rows):
        self.cur = Cursor(rows)
        self.closed = False

    def cursor(self):
        return self.cur

    def close(self):
        self.closed = True


@pytest.fixture
def configured(monkeypatch):
    connections = []

    def connect(**kwargs):
        connection = Connection(ROWS)
        connections.append(connection)
        return connection

    monkeypatch.setenv("FHEM_MCP_CONFIGDB_HOST", "db.invalid")
    monkeypatch.setenv("FHEM_MCP_CONFIGDB_USER", "reader")
    monkeypatch.setenv("FHEM_MCP_CONFIGDB_PASSWORD", "test-only")
    monkeypatch.delenv("FHEM_MCP_CONFIGDB_PASSWORD_FILE", raising=False)
    monkeypatch.setattr(pymysql, "connect", connect)
    return connections


def test_saved_version_query_and_provenance(configured):
    backend = FhemMcpServer(Path("tests/fixtures"))
    result = backend.get_device("configdb", "Buderus")
    assert result["source"] == {"kind": "configdb", "version": 0, "version_uuid": "current", "row_index": 0}
    assert result["definition"] == "host"
    assert result["attributes"][1]["value"] == "first\nsecond;;"
    assert result["meta"]["orphan_attributes"] == 1
    assert configured[0].cur.calls == [
        ("START TRANSACTION READ ONLY", None), (SNAPSHOT_SQL, (0, MAX_ROWS + 1))]
    assert "v.VERSION = %s" in SNAPSHOT_SQL and "ORDER BY c.VERSION" in SNAPSHOT_SQL
    assert "c.VERSIONUUID = v.VERSIONUUID" in SNAPSHOT_SQL
    assert configured[0].closed


def test_existing_tools_and_file_compatibility(configured):
    backend = FhemMcpServer(Path("tests/fixtures"))
    assert backend.list_rooms()["rooms"]["Heizung"] == ["Buderus"]
    assert backend.list_groups("configdb")["groups"] == {"Pets": ["cat"]}
    assert backend.find_devices_by_type("configdb", "BDKM")["matches"][0]["name"] == "Buderus"
    assert backend.find_devices_by_attr("configdb", "alias", "Tikki")["matches"][0]["name"] == "cat"
    assert backend.list_attributes("configdb", "cat")["attributes"]["cat"][0]["value"] == "Tikki"
    assert backend.get_device_full("cat")["name"] == "cat"
    assert backend.list_config_summary()["device_count"] == 2
    assert backend.search_config("first")["matches"][0]["text"].endswith("first\nsecond;;")
    assert isinstance(backend.list_devices("fhem.cfg"), list)
    with pytest.raises(ValueError, match="file validation"):
        backend.validate_config("configdb")


def test_cursor_and_compact(configured):
    backend = FhemMcpServer(Path("tests/fixtures"))
    page = backend.list_devices("configdb", "table", False, 1)
    assert page["rows"] == [["Buderus", "BDKM"]]
    assert page["truncated"]
    assert backend.list_devices("configdb", "table", False, 1, page["next_cursor"])["rows"] == [["cat", "dummy"]]
    with pytest.raises(ValueError, match="stale cursor"):
        backend.list_devices("configdb", cursor="old:1")
    compact = backend.get_device("configdb", "Buderus", "compact")
    assert "definition" not in compact and compact["attributes"]["room"] == "Heizung,Warmwasser"


def test_stdio_dispatch(configured):
    server = StdioMcpServer(config_root=Path("tests/fixtures"))
    result = server._handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                    "params": {"name": "list_config_summary", "arguments": {"relative_path": "configdb"}}})
    assert json.loads(result["result"]["content"][0]["text"])["device_count"] == 2


@pytest.mark.parametrize("rows", [[], ROWS + [("define", "old", "dummy", "", 0, "old")],
                                    ROWS + [("define", "dup", "dummy", "", 0, "current")]])
def test_missing_or_inconsistent_snapshot(rows):
    conn = Connection(rows)
    with pytest.raises(ValueError, match="configDB"):
        ConfigDB(lambda: conn).snapshot()
    assert conn.closed


def test_database_error_is_sanitized():
    def connect():
        raise pymysql.OperationalError(1045, "private details")
    with pytest.raises(ValueError, match="read-only database request failed") as err:
        ConfigDB(connect).snapshot()
    assert "private details" not in str(err.value)


def test_unconfigured_source(monkeypatch):
    monkeypatch.delenv("FHEM_MCP_CONFIGDB_HOST", raising=False)
    backend = FhemMcpServer(Path("tests/fixtures"))
    with pytest.raises(ValueError, match="not configured"):
        backend.list_devices("configdb")
    assert isinstance(backend.list_devices("fhem.cfg"), list)


def test_real_mariadb_version_join_and_select_only(monkeypatch):
    import os
    port = os.environ.get("FHEM_MCP_TEST_MARIADB_PORT")
    if not port:
        pytest.skip("isolated MariaDB CI service not configured")
    settings = {"host": "127.0.0.1", "port": int(port),
                "database": "configDB", "charset": "utf8mb4", "autocommit": True}
    admin = pymysql.connect(**settings, user="root", password="ci-fixture-only")
    try:
        with admin.cursor() as cur:
            cur.execute("CREATE TABLE fhemversions (VERSION INT, VERSIONUUID CHAR(50), VERSIONTAG CHAR(50))")
            cur.execute("CREATE TABLE fhemconfig (COMMAND VARCHAR(32), DEVICE VARCHAR(64), P1 VARCHAR(64), P2 TEXT, VERSION INT, VERSIONUUID CHAR(50))")
            cur.executemany("INSERT INTO fhemversions VALUES (%s,%s,%s)", [(0, "current", ""), (1, "old", ""), (-1, "temp", "")])
            # Insert in reverse order so the adapter must use the ordinal, not insertion order.
            cur.executemany("INSERT INTO fhemconfig VALUES (%s,%s,%s,%s,%s,%s)", list(reversed(ROWS)) + [
                ("define", "old_device", "dummy", "obsolete", 0, "old"),
                ("define", "temp_device", "dummy", "temporary", 0, "temp"),
                ("attr", "Buderus", "alias", "Heizung Süd", 8, "current"),
            ])
            cur.execute("CREATE USER 'mcp_fixture'@'%' IDENTIFIED BY 'fixture-reader-only'")
            cur.execute("GRANT SELECT ON configDB.fhemconfig TO 'mcp_fixture'@'%'")
            cur.execute("GRANT SELECT ON configDB.fhemversions TO 'mcp_fixture'@'%'")
    finally:
        admin.close()
    monkeypatch.setenv("FHEM_MCP_CONFIGDB_HOST", settings["host"])
    monkeypatch.setenv("FHEM_MCP_CONFIGDB_PORT", port)
    monkeypatch.setenv("FHEM_MCP_CONFIGDB_DATABASE", "configDB")
    monkeypatch.setenv("FHEM_MCP_CONFIGDB_USER", "mcp_fixture")
    monkeypatch.setenv("FHEM_MCP_CONFIGDB_PASSWORD", "fixture-reader-only")
    monkeypatch.delenv("FHEM_MCP_CONFIGDB_PASSWORD_FILE", raising=False)
    db = ConfigDB.from_env()
    assert db is not None
    snapshot = db.snapshot()
    assert set(snapshot.devices) == {"Buderus", "cat"}
    assert snapshot.devices["Buderus"].attributes["alias"].p2 == "Heizung Süd"
    assert snapshot.devices["Buderus"].attributes["comment"].p2 == "first\nsecond;;"
    reader = pymysql.connect(**settings, user="mcp_fixture", password="fixture-reader-only")
    try:
        with reader.cursor() as cur:
            with pytest.raises(pymysql.MySQLError):
                cur.execute("DELETE FROM fhemconfig WHERE 1=0")
    finally:
        reader.close()
