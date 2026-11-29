"""Generic, bounded discovery over the actual visible FHEM runtime inventory."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from time import monotonic
from typing import Callable

CACHE_SECONDS = 5
MAX_RESPONSE_BYTES = 32 * 1024 * 1024
MAX_DEVICES = 20_000
MAX_OUTPUT_BYTES = 12_000
MAX_READING_NAMES = 24
MAX_READING_MATCHES = 8
MAX_VALUE_CHARS = 512
METADATA = ("alias", "room", "group", "model", "subType", "deviceTypes", "comment")


def normalize(value: str) -> str:
    return "".join(c for c in value.casefold() if c.isalnum())


def terms(value: str) -> list[str]:
    # Split normal text and camelCase without a language/device-specific dictionary.
    value = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", value)
    value = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", value)
    return list(dict.fromkeys(normalize(v) for v in re.split(r"[\W_]+", value) if normalize(v)))


def mapping(value: object, field: str) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"Live discovery: invalid {field} in inventory")
    return value


def text(value: object, field: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"Live discovery: invalid {field} in inventory")
    return value


@dataclass
class Device:
    name: str
    device_type: str
    attributes: dict[str, str]
    readings: dict[str, tuple[str | None, str | None]]


@dataclass
class Inventory:
    devices: list[Device]
    captured_at: str
    captured_monotonic: float

    @classmethod
    def parse(cls, raw: str) -> Inventory:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError("Live discovery: invalid JSON inventory") from exc
        if not isinstance(data, dict) or not isinstance(data.get("Results"), list):
            raise ValueError("Live discovery: missing Results")
        rows = data["Results"]
        if type(data.get("totalResultsReturned")) is not int or data["totalResultsReturned"] != len(rows):
            raise ValueError("Live discovery: inconsistent result count")
        if len(rows) > MAX_DEVICES:
            raise ValueError("Live discovery: inventory exceeds device limit")
        devices = []
        names = set()
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("Live discovery: invalid inventory row")
            name = text(row.get("Name"), "device name")
            if not name or name in names:
                raise ValueError("Live discovery: missing or duplicate device name")
            names.add(name)
            internals = mapping(row.get("Internals"), "Internals")
            attrs = mapping(row.get("Attributes"), "Attributes")
            readings = {}
            for key, value in mapping(row.get("Readings"), "Readings").items():
                if not isinstance(value, dict):
                    raise ValueError("Live discovery: invalid reading")
                reading_value, timestamp = value.get("Value"), value.get("Time")
                if any(v is not None and not isinstance(v, str) for v in (reading_value, timestamp)):
                    raise ValueError("Live discovery: invalid reading value or timestamp")
                readings[key] = (reading_value, timestamp)
            devices.append(Device(
                name, text(internals.get("TYPE"), "TYPE"),
                {k: text(attrs[k], k) for k in METADATA if k in attrs and attrs[k] is not None},
                readings,
            ))
        return cls(devices, datetime.now(timezone.utc).isoformat(), monotonic())


def clipped(value: str | None, limit: int = MAX_VALUE_CHARS) -> str | None:
    return value[:limit] if value is not None else None


def size(value: object) -> int:
    return len(json.dumps(value, ensure_ascii=False).encode("utf-8"))


def exact_dimension(value: str, selector: str) -> bool:
    return not selector or normalize(selector) in {normalize(v) for v in value.split(",")}


@dataclass
class Match:
    device: Device
    score: int
    evidence: list[str]
    reading_names: list[str]

    def result(self) -> dict:
        d = self.device
        names = sorted(d.readings, key=str.casefold)
        chosen = self.reading_names[:MAX_READING_MATCHES]
        values = {}
        clipped_values = []
        for name in chosen:
            value, timestamp = d.readings[name]
            values[name] = [clipped(value), clipped(timestamp, 128)]
            if (value is not None and len(value) > MAX_VALUE_CHARS) or (timestamp is not None and len(timestamp) > 128):
                clipped_values.append(name)
        # Values already identify the matching readings. Do not fill the remaining
        # name budget with unrelated readings unless discovery found no reading hit.
        displayed_names = chosen if chosen else names[:MAX_READING_NAMES]
        result = {
            "name": d.name, "type": d.device_type,
            "match_evidence": self.evidence[:8],
            "matched_readings": values,
            "matched_reading_count": len(self.reading_names),
            "reading_names": displayed_names,
            "reading_count": len(names),
            "omitted_reading_names": len(names) - len(displayed_names),
            "omitted_matched_readings": len(self.reading_names) - len(chosen),
        }
        for k in ("alias", "room", "group"):
            if d.attributes.get(k):
                result[k] = clipped(d.attributes[k])
        if clipped_values:
            result["truncated_reading_values"] = clipped_values
        if len(self.evidence) > 8:
            result["omitted_match_evidence"] = len(self.evidence) - 8
        shortened = [k for k in ("alias", "room", "group") if len(d.attributes.get(k, "")) > MAX_VALUE_CHARS]
        if shortened:
            result["truncated_metadata"] = shortened
        return result


def match_device(d: Device, query: str, room: str, group: str, reading: str, device_type: str) -> Match | None:
    if not exact_dimension(d.attributes.get("room", ""), room) or not exact_dimension(d.attributes.get("group", ""), group):
        return None
    if device_type and normalize(d.device_type) != normalize(device_type):
        return None
    query_terms = terms(query)
    reading_terms = terms(reading)
    normalized_reading = normalize(reading)
    normalized_query = normalize(query)
    fields = {"name": d.name, "type": d.device_type, **d.attributes}
    normalized_fields = {k: normalize(v) for k, v in fields.items()}
    normalized_readings = {k: normalize(k) for k in d.readings}

    def supported(value: str, wanted: list[str], normalized_wanted: str) -> set[str]:
        # Preserve exact separator/case-insensitive identifiers, otherwise
        # match complete words, never arbitrary prefixes (wind != window).
        if wanted and normalize(value) == normalized_wanted:
            return set(wanted)
        return set(terms(value)).intersection(wanted)

    field_hits = {k: supported(v, query_terms, normalized_query) for k, v in fields.items()}
    reading_hits = {k: supported(k, query_terms, normalized_query) for k in d.readings}
    if reading:
        eligible = [k for k in d.readings if
                    set(reading_terms) <= supported(k, reading_terms, normalized_reading)]
        if not eligible:
            return None
    else:
        eligible = list(d.readings)
    # Each query term must be supported by actual name/metadata/reading evidence.
    # Terms may span fields (e.g. room + reading). No semantic capability inference.
    if any(not any(t in hits for hits in field_hits.values()) and
           not any(t in reading_hits[k] for k in eligible) for t in query_terms):
        return None
    # For an exact reading identifier, do not include unrelated readings
    # solely because one component of its compound name also occurs there.
    exact_readings = [k for k in eligible if query and normalized_readings[k] == normalized_query]
    matched = [k for k in eligible if reading or reading_hits[k]]
    if exact_readings and not reading:
        matched = exact_readings
    matched.sort(key=lambda k: (
        -int(bool(normalized_reading) and normalized_readings[k] == normalized_reading),
        -int(bool(query) and normalized_readings[k] == normalize(query)),
        -len(reading_hits[k]),
        k.casefold(), k,
    ))
    evidence = [f"reading:{k}" for k in matched]
    evidence += [f"metadata:{k}" for k, hits in field_hits.items() if hits]
    if room:
        evidence.append("filter:room")
    if group:
        evidence.append("filter:group")
    if device_type:
        evidence.append("filter:type")
    if query and query == d.name:
        score = 1100
    elif query and normalized_query in {normalized_fields["name"], normalized_fields.get("alias", "")}:
        score = 1000
    elif matched:
        score = 500 + min(49, max(len(reading_hits[k]) for k in matched) * 10)
        if any(normalized_readings[k] == normalized_query for k in matched):
            score += 50
        if reading and any(normalized_readings[k] == normalized_reading for k in matched):
            score += 100
    elif query_terms and set(query_terms) <= field_hits["name"]:
        score = 200
    else:
        score = 100
    return Match(d, score, evidence, matched)


class LiveDiscovery:
    def __init__(self, fetch: Callable[[], str]) -> None:
        self._fetch = fetch
        self._inventory: Inventory | None = None

    def inventory(self) -> Inventory:
        if self._inventory is None or monotonic() - self._inventory.captured_monotonic >= CACHE_SECONDS:
            # Never fall back to stale data if refresh fails.
            self._inventory = Inventory.parse(self._fetch())
        return self._inventory

    def search(self, query: str = "", room: str = "", group: str = "", reading: str = "",
               device_type: str = "", limit: int = 10, cursor: str | None = None) -> dict:
        selectors = (query, room, group, reading, device_type)
        if any(not isinstance(v, str) or len(v) > 200 or (v and not normalize(v)) for v in selectors):
            raise ValueError("Live discovery: selectors must be text up to 200 characters")
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError("Live discovery: limit must be between 1 and 50")
        inv = self.inventory()
        matches = [m for d in inv.devices if
                   (m := match_device(d, query, room, group, reading, device_type)) is not None]
        matches.sort(key=lambda m: (-m.score, m.device.name.casefold(), m.device.name))
        fingerprint = sha256(json.dumps([selectors, [m.device.name for m in matches]], ensure_ascii=False).encode()).hexdigest()[:24]
        offset = 0
        if cursor is not None:
            prefix, sep, position = cursor.rpartition(":")
            if not sep or prefix != fingerprint or not position.isascii() or not position.isdecimal() or len(position) > 8:
                raise ValueError("Live discovery: invalid or stale cursor; restart search")
            offset = int(position)
            if offset >= len(matches):
                raise ValueError("Live discovery: cursor outside result set")
        result = {
            "source": "live_fhem_http",
            "coverage": "Devices and readings visible to the configured FHEMWEB endpoint; ignored/hidden or unauthorized data may be absent.",
            "captured_at_utc": inv.captured_at,
            "snapshot_age_seconds": round(monotonic() - inv.captured_monotonic, 3),
            "scanned_devices": len(inv.devices),
            "total_matches": len(matches),
            "matches": [],
            "count": 0, "truncated": False, "next_cursor": None,
            "reading_value_format": ["value", "fhem_timestamp"],
        }
        for m in matches[offset:offset + limit]:
            entry = m.result()
            if size(result) + size(entry) + 200 > MAX_OUTPUT_BYTES:
                break
            result["matches"].append(entry)
        count = len(result["matches"])
        if count == 0 and offset < len(matches):
            raise ValueError("Live discovery: first matching device exceeds response budget; use exact detail tool")
        end = offset + count
        result.update(count=count, truncated=end < len(matches),
                      next_cursor=f"{fingerprint}:{end}" if end < len(matches) else None)
        return result
