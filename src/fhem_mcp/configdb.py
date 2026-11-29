"""Read-only adapter for saved FHEM configDB rows, not live runtime state."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import json
import os
from typing import Any, Callable

import pymysql

SOURCE = "configdb"
MAX_ROWS = 50_000
MAX_SNAPSHOT_BYTES = 16 * 1024 * 1024
MAX_OUTPUT_BYTES = 48_000
# fhemversions.VERSION is the saved config version. fhemconfig.VERSION
# is the ordinal within that snapshot, not the saved config version.
SNAPSHOT_SQL = (
    "SELECT c.COMMAND, c.DEVICE, c.P1, c.P2, c.VERSION, c.VERSIONUUID "
    "FROM fhemconfig AS c JOIN fhemversions AS v "
    "ON c.VERSIONUUID = v.VERSIONUUID "
    "WHERE v.VERSION = %s ORDER BY c.VERSION LIMIT %s"
)


@dataclass(frozen=True)
class Record:
    command: str
    device: str
    p1: str
    p2: str | None
    ordinal: int
    uuid: str

    def source(self) -> dict[str, object]:
        return {"kind": SOURCE, "version": 0, "version_uuid": self.uuid,
                "row_index": self.ordinal}

    def text(self) -> str:
        return " ".join((self.command, self.device, self.p1) +
                        ((self.p2,) if self.p2 is not None else ()))


@dataclass
class Device:
    definition: Record
    attributes: dict[str, Record] = field(default_factory=dict)


@dataclass
class Snapshot:
    records: list[Record]
    devices: dict[str, Device] = field(init=False, default_factory=dict)
    orphan_attributes: int = field(init=False, default=0)
    unmodeled_commands: int = field(init=False, default=0)
    duplicate_definitions: int = field(init=False, default=0)

    def __post_init__(self) -> None:
        if not self.records:
            raise ValueError("configDB: saved version 0 is missing or empty")
        uuid = self.records[0].uuid
        seen = set()
        for record in self.records:
            if not uuid or record.uuid != uuid or record.ordinal in seen:
                raise ValueError("configDB: inconsistent version 0 or duplicate row ordinal")
            seen.add(record.ordinal)
            if record.command == "define" and record.device and record.p1:
                if record.device in self.devices:
                    self.duplicate_definitions += 1
                self.devices[record.device] = Device(record)
            elif record.command == "attr":
                target = self.devices.get(record.device)
                if target is None:
                    self.orphan_attributes += 1
                else:
                    target.attributes[record.p1] = record
            else:
                self.unmodeled_commands += 1

    def meta(self) -> dict[str, object]:
        return {"source": SOURCE, "version": 0,
                "version_uuid": self.records[0].uuid,
                "saved_config_only": True,
                "record_count": len(self.records),
                "device_count": len(self.devices),
                "unmodeled_commands": self.unmodeled_commands,
                "orphan_attributes": self.orphan_attributes,
                "duplicate_definitions": self.duplicate_definitions,
                "coverage": "Best-effort saved define/attr records; commands are not executed. Live state and unsaved changes are not included."}


def bounded(value: Any) -> Any:
    if len(json.dumps(value, ensure_ascii=False).encode("utf-8")) > MAX_OUTPUT_BYTES:
        raise ValueError("configDB: response exceeds output budget; narrow the query or reduce the page size")
    return value


class ConfigDB:
    """Operator-configured connection factory, one bounded snapshot per tool call."""

    def __init__(self, connect: Callable[[], Any]) -> None:
        self._connect = connect

    @classmethod
    def from_env(cls) -> ConfigDB | None:
        host = os.environ.get("FHEM_MCP_CONFIGDB_HOST")
        if not host:
            return None
        user = os.environ.get("FHEM_MCP_CONFIGDB_USER")
        password = os.environ.get("FHEM_MCP_CONFIGDB_PASSWORD")
        password_file = os.environ.get("FHEM_MCP_CONFIGDB_PASSWORD_FILE")
        if password_file:
            if password is not None:
                raise ValueError("configDB: configure only one password source")
            password = Path(password_file).read_text(encoding="utf-8").rstrip("\r\n")
        if not user or not password:
            raise ValueError("configDB: user and password are required")
        port = int(os.environ.get("FHEM_MCP_CONFIGDB_PORT", "3306"))
        if not 1 <= port <= 65535:
            raise ValueError("configDB: invalid port")
        database = os.environ.get("FHEM_MCP_CONFIGDB_DATABASE", "configDB")
        return cls(lambda: pymysql.connect(
            host=host, port=port, user=user, password=password,
            database=database, charset="utf8mb4", autocommit=False,
            connect_timeout=5, read_timeout=15, write_timeout=5,
            cursorclass=pymysql.cursors.SSCursor,
        ))

    def snapshot(self) -> Snapshot:
        conn = None
        try:
            conn = self._connect()
            cursor = conn.cursor()
            cursor.execute("START TRANSACTION READ ONLY")
            cursor.execute(SNAPSHOT_SQL, (0, MAX_ROWS + 1))
            rows = []
            size = 0
            for command, device, p1, p2, ordinal, uuid in cursor:
                size += sum(len(str(v).encode("utf-8")) for v in (command, device, p1, p2, ordinal, uuid) if v is not None)
                if len(rows) >= MAX_ROWS or size > MAX_SNAPSHOT_BYTES:
                    raise ValueError("configDB: snapshot exceeds configured safety bounds")
                rows.append(Record(command or "", device or "", p1 or "", p2,
                                   int(ordinal), (uuid or "").strip()))
            cursor.close()
            return Snapshot(rows)
        except (pymysql.MySQLError, OSError) as exc:
            raise ValueError("configDB: read-only database request failed") from exc
        finally:
            if conn is not None:
                conn.close()

    @staticmethod
    def _identity(dev: Device, include_source: bool = True) -> dict[str, Any]:
        r = dev.definition
        return {"name": r.device, "device_type": r.p1,
                **({"source": r.source()} if include_source else {})}

    def list_devices(self, format: str = "full", include_source: bool = True,
                     limit: int | None = None, cursor: str | None = None) -> dict:
        s = self.snapshot()
        limit = 100 if limit is None else limit
        if not 1 <= limit <= 500:
            raise ValueError("configDB: limit must be between 1 and 500")
        uuid = s.records[0].uuid
        offset = 0
        if cursor is not None:
            prefix, sep, number = cursor.rpartition(":")
            if not sep or prefix != uuid or not number.isascii() or not number.isdecimal():
                raise ValueError("configDB: invalid or stale cursor; restart pagination")
            offset = int(number)
        devices = sorted(s.devices.values(), key=lambda d: d.definition.device)
        if offset > len(devices):
            raise ValueError("configDB: cursor outside snapshot")
        page = devices[offset:offset + limit]
        end = offset + len(page)
        result = {"meta": s.meta(), "count": len(page), "total": len(devices),
                  "truncated": end < len(devices),
                  "next_cursor": f"{uuid}:{end}" if end < len(devices) else None}
        if format == "table":
            result["columns"] = ["name", "type"] + (["row_index"] if include_source else [])
            result["rows"] = [[d.definition.device, d.definition.p1] +
                              ([d.definition.ordinal] if include_source else []) for d in page]
        else:
            result["devices"] = [self._identity(d, include_source) for d in page]
        return bounded(result)

    def get_device(self, name: str, format: str = "full",
                   include_source: bool = False, include_raw: bool = False) -> dict | None:
        s = self.snapshot()
        dev = s.devices.get(name)
        if dev is None:
            return None
        r = dev.definition
        result = {"meta": s.meta(), **self._identity(dev, format == "full" or include_source)}
        if format == "full" or include_raw:
            result["definition"] = r.p2
        if format == "full":
            result["attributes"] = [{"name": a.p1, "value": a.p2, "source": a.source()}
                                    for a in dev.attributes.values()]
        else:
            result["attributes"] = {a.p1: a.p2 for a in dev.attributes.values()}
            if include_source:
                result["attribute_sources"] = {a.p1: a.source() for a in dev.attributes.values()}
        return bounded(result)

    def list_dimension(self, attr: str, value: str | None = None) -> dict:
        s = self.snapshot()
        groups: dict[str, list[str]] = {}
        for name, dev in s.devices.items():
            r = dev.attributes.get(attr)
            if r is None:
                continue
            for token in dict.fromkeys(x.strip() for x in (r.p2 or "").split(",")):
                if token and (value is None or value == token):
                    groups.setdefault(token, []).append(name)
        return bounded({"meta": s.meta(), attr + "s": {k: sorted(v) for k, v in sorted(groups.items())}})

    def list_attributes(self, name: str | None) -> dict:
        s = self.snapshot()
        return bounded({"meta": s.meta(), "attributes": {
            n: [{"name": a.p1, "value": a.p2, "source": a.source()} for a in d.attributes.values()]
            for n, d in s.devices.items() if name is None or n == name}})

    def find_by_attr(self, attribute: str, value: str | None) -> dict:
        s = self.snapshot()
        found = []
        for d in s.devices.values():
            a = d.attributes.get(attribute)
            if a is not None and (value is None or a.p2 == value):
                found.append({**self._identity(d), "matching_attribute": a.p1,
                              "matching_value": a.p2, "attribute_source": a.source()})
        return bounded({"meta": s.meta(), "matches": found})

    def find_by_type(self, device_type: str) -> dict:
        s = self.snapshot()
        return bounded({"meta": s.meta(), "matches": [
            self._identity(d) for d in s.devices.values() if d.definition.p1 == device_type]})

    def summary(self) -> dict:
        s = self.snapshot()
        counts: dict[str, int] = {}
        for d in s.devices.values():
            t = d.definition.p1
            counts[t] = counts.get(t, 0) + 1
        return bounded({"meta": s.meta(), "device_count": len(s.devices),
                        "type_counts": dict(sorted(counts.items()))})

    def search(self, pattern: str) -> dict:
        if not pattern.strip() or len(pattern) > 500:
            raise ValueError("configDB: search pattern must be nonempty and at most 500 characters")
        s = self.snapshot()
        matches = []
        total = 0
        # Same literal, case-sensitive semantics as the file-based search.
        for r in s.records:
            text = r.text()
            if pattern not in text:
                continue
            total += 1
            if len(matches) < 50:
                entry = {"source": r.source(), "text": text}
                if len(json.dumps(matches + [entry], ensure_ascii=False).encode("utf-8")) <= MAX_OUTPUT_BYTES - 2000:
                    matches.append(entry)
        return bounded({"meta": s.meta(), "total_matches": total, "matches": matches,
                        "truncated": len(matches) < total,
                        "hint": "Narrow the pattern for omitted matches; records are not executed."})
