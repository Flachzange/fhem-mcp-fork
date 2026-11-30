"""Generic, bounded discovery over the actual visible FHEM runtime inventory."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from time import monotonic
from typing import Callable
import unicodedata

CACHE_SECONDS = 5
MAX_RESPONSE_BYTES = 32 * 1024 * 1024
MAX_DEVICES = 20_000
MAX_OUTPUT_BYTES = 12_000
MAX_READING_NAMES = 24
MAX_READING_MATCHES = 8
MAX_VALUE_CHARS = 512
FACET_FIELDS = ("reading", "room", "group", "device_type")
FACET_PREVIEW_BYTES = 2000
COMPACT_COLUMNS = ["name", "type", "alias", "room", "group", "match_evidence", "match_quality",
                   "matched_readings", "other_reading_names", "reading_count", "omissions",
                   "attribute_count", "matched_attributes", "disable", "device_state"]
METADATA = ("alias", "room", "group", "model", "subType", "deviceTypes", "comment")


UMLAUT_EXPANSIONS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue"})


def normalize(value: str) -> str:
    folded = unicodedata.normalize("NFC", value).casefold()
    if not folded.isascii():
        folded = folded.translate(UMLAUT_EXPANSIONS)
    return "".join(c for c in folded if c.isalnum())


def terms(value: str) -> list[str]:
    # Split normal text and camelCase without a language/device-specific dictionary.
    value = unicodedata.normalize("NFC", value)
    value = re.sub(r"(?<=[A-ZÄÖÜẞ])(?=[A-ZÄÖÜẞ][a-zäöüß])", " ", value)
    value = re.sub(r"(?<=[a-zäöüß0-9])(?=[A-ZÄÖÜẞ])", " ", value)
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
                {k: text(v, k) for k, v in attrs.items() if v is not None},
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
    quality: str
    include_state: bool

    def result(self) -> dict:
        d = self.device
        names = sorted(d.readings, key=str.casefold)
        chosen = self.reading_names[:MAX_READING_MATCHES]
        clipped_values = []

        def reading_pair(name: str) -> list[str | None]:
            value, timestamp = d.readings[name]
            if (value is not None and len(value) > MAX_VALUE_CHARS) or (timestamp is not None and len(timestamp) > 128):
                clipped_values.append(name)
            return [clipped(value), clipped(timestamp, 128)]

        values = {name: reading_pair(name) for name in chosen}
        # Values already identify the matching readings. Do not fill the remaining
        # name budget with unrelated readings unless discovery found no reading hit.
        displayed_names = chosen if chosen else names[:MAX_READING_NAMES]
        result = {
            "name": d.name, "type": d.device_type,
            "match_evidence": self.evidence[:8],
            "match_quality": self.quality,
            "matched_readings": values,
            "matched_reading_count": len(self.reading_names),
            "reading_names": displayed_names,
            "reading_count": len(names),
            "omitted_reading_names": len(names) - len(displayed_names),
            "omitted_matched_readings": len(self.reading_names) - len(chosen),
        }
        if self.include_state:
            result["device_state"] = values["state"] if "state" in values else reading_pair("state")
        matched_keys = {item.removeprefix("metadata:") for item in self.evidence if item.startswith("metadata:")}
        result["attribute_count"] = len(d.attributes)
        result["matched_attributes"] = {k: clipped(d.attributes[k]) for k in METADATA
                                        if k in matched_keys and k in d.attributes}
        if "disable" in d.attributes:
            result["disable"] = clipped(d.attributes["disable"])
        for k in ("alias", "room", "group"):
            if d.attributes.get(k):
                result[k] = clipped(d.attributes[k])
        if clipped_values:
            result["truncated_reading_values"] = clipped_values
        if len(self.evidence) > 8:
            result["omitted_match_evidence"] = len(self.evidence) - 8
        shortened = [k for k in sorted({"alias", "room", "group", "disable", *result["matched_attributes"]}) if len(d.attributes.get(k, "")) > MAX_VALUE_CHARS]
        if shortened:
            result["truncated_metadata"] = shortened
        return result

    def compact_result(self) -> list:
        r = self.result()
        omissions = {k: r[k] for k in (
            "omitted_reading_names", "omitted_matched_readings", "omitted_match_evidence",
            "truncated_reading_values", "truncated_metadata") if r.get(k)}
        return [r["name"], r["type"], r.get("alias"), r.get("room"), r.get("group"),
                r["match_evidence"], r["match_quality"], r["matched_readings"],
                [] if r["matched_readings"] else r["reading_names"],
                r["reading_count"], omissions, r["attribute_count"], r["matched_attributes"], r.get("disable"),
                r.get("device_state")]


def match_device(d: Device, query: str, room: str, group: str, reading: str, device_type: str) -> Match | None:
    if not exact_dimension(d.attributes.get("room", ""), room) or not exact_dimension(d.attributes.get("group", ""), group):
        return None
    if device_type and normalize(d.device_type) != normalize(device_type):
        return None
    query_terms = terms(query)
    reading_terms = terms(reading)
    normalized_reading = normalize(reading)
    normalized_query = normalize(query)
    fields = {"name": d.name, "type": d.device_type, **{k: d.attributes[k] for k in METADATA if k in d.attributes}}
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
    # Rank lexical specificity, not the presumed semantic role of a module.
    # Room/group assignments are individual attribute values, not a single string.
    exact_fields = [k for k, v in normalized_fields.items()
                    if query and v == normalized_query]
    for k in ("room", "group"):
        if query and exact_dimension(d.attributes.get(k, ""), query) and k not in exact_fields:
            exact_fields.append(k)
    evidence += [f"exact:metadata:{k}" for k in exact_fields]
    evidence += [f"exact:reading:{k}" for k in matched
                 if (query and normalized_readings[k] == normalized_query)
                 or (reading and normalized_readings[k] == normalized_reading)]
    if query and query == d.name:
        score, quality = 1100, "literal_identity"
    elif query and normalized_query in {normalized_fields["name"], normalized_fields.get("alias", "")}:
        score, quality = 1000, "normalized_identity"
    elif reading and any(normalized_readings[k] == normalized_reading for k in matched):
        score, quality = 900, "exact_reading_filter"
    elif exact_fields or exact_readings:
        score, quality = 800, "exact_query_field"
    elif query_terms and (any(set(query_terms) <= hits for hits in field_hits.values())
                          or any(set(query_terms) <= reading_hits[k] for k in eligible)):
        score, quality = 400, "all_query_tokens_in_field"
        # Only within the same non-exact lexical tier, prefer usable values
        # over name-only hits. Never outrank an exact field on this basis.
        score += int(bool(matched))
    elif query_terms:
        score, quality = 200, "query_tokens_across_fields"
    else:
        score, quality = 100, "filters_only"
    include_state = bool(query_terms) and not reading and "state" in d.readings and any(
        set(query_terms) <= field_hits.get(key, set()) for key in ("name", "alias")
    )
    return Match(d, score, evidence, matched, quality, include_state)


def facet_counts(matches: list[Match]) -> dict[str, Counter]:
    counts = {k: Counter() for k in FACET_FIELDS}
    for match in matches:
        d = match.device
        counts["reading"].update(d.readings.keys())
        for key in ("room", "group"):
            counts[key].update({v.strip() for v in d.attributes.get(key, "").split(",") if v.strip()})
        if d.device_type:
            counts["device_type"].update([d.device_type])
    return counts


def facet_preview(counts: dict[str, Counter]) -> dict:
    # Alternate common and uncommon values. This is a sample, not a
    # semantic ranking. Full alphabetical facet pages are always available.
    result = {k: {"distinct": len(c), "entries": [], "omitted": len(c)}
              for k, c in counts.items()}
    for key, counter in counts.items():
        common = sorted(counter, key=lambda n: (-counter[n], n.casefold(), n))
        rare = sorted(counter, key=lambda n: (counter[n], n.casefold(), n))
        candidates = list(dict.fromkeys(n for pair in zip(common, rare) for n in pair))
        for name in candidates:
            entry = result[key]
            if len(entry["entries"]) >= (12 if key == "reading" else 6):
                break
            entry["entries"].append([name, counter[name]])
            entry["omitted"] -= 1
            if size(result) > FACET_PREVIEW_BYTES:
                entry["entries"].pop()
                entry["omitted"] += 1
    return result


def page_offset(cursor: str | None, fingerprint: str, total: int) -> int:
    if cursor is None:
        return 0
    if not isinstance(cursor, str) or len(cursor) > 64:
        raise ValueError("Live discovery: invalid or stale cursor; restart search")
    prefix, sep, position = cursor.rpartition(":")
    if not sep or prefix != fingerprint or not position.isascii() or not position.isdecimal() or len(position) > 8:
        raise ValueError("Live discovery: invalid or stale cursor; restart search")
    offset = int(position)
    if offset >= total:
        raise ValueError("Live discovery: cursor outside result set")
    return offset


def fingerprint_for(value: object) -> str:
    return sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()[:24]


def append_page(result: dict, key: str, entries: list, offset: int, limit: int,
                fingerprint: str) -> dict:
    total = len(entries)
    result[key] = []
    result.update(count=0, truncated=offset < total, next_cursor=None)
    for entry in entries[offset:offset + limit]:
        result[key].append(entry)
        count = len(result[key])
        end = offset + count
        result.update(count=count, truncated=end < total,
                      next_cursor=f"{fingerprint}:{end}" if end < total else None)
        if size(result) > MAX_OUTPUT_BYTES:
            result[key].pop()
            break
    count = len(result[key])
    end = offset + count
    result.update(count=count, truncated=end < total,
                  next_cursor=f"{fingerprint}:{end}" if end < total else None)
    if (not count and offset < total) or size(result) > MAX_OUTPUT_BYTES:
        raise ValueError("Live discovery: first result exceeds response budget; narrow search or use exact detail tool")
    return result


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
               device_type: str = "", limit: int = 10, cursor: str | None = None,
               format: str = "full", facet: str | None = None, include_disabled: bool = False) -> dict:
        selectors = (query, room, group, reading, device_type)
        if any(not isinstance(v, str) or len(v) > 200 or (v and not normalize(v)) for v in selectors):
            raise ValueError("Live discovery: selectors must be text up to 200 characters")
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError("Live discovery: limit must be between 1 and 50")
        if format not in ("full", "compact") or (facet is not None and facet not in FACET_FIELDS):
            raise ValueError("Live discovery: invalid format or facet")
        if type(include_disabled) is not bool:
            raise ValueError("Live discovery: include_disabled must be boolean")
        inv = self.inventory()
        matches = [m for d in inv.devices if (include_disabled or d.attributes.get("disable") != "1") and
                   (m := match_device(d, query, room, group, reading, device_type)) is not None]
        matches.sort(key=lambda m: (-m.score, m.device.name.casefold(), m.device.name))
        counts = facet_counts(matches)
        result = {
            "source": "live_fhem_http",
            "coverage": "Devices and readings visible to the configured FHEMWEB endpoint; ignored/hidden or unauthorized data may be absent.",
            "captured_at_utc": inv.captured_at,
            "snapshot_age_seconds": round(monotonic() - inv.captured_monotonic, 3),
            "include_disabled": include_disabled,
            "scanned_devices": len(inv.devices),
            "total_matches": len(matches),
        }
        if facet is not None:
            counter = counts[facet]
            names = sorted(counter, key=lambda n: (n.casefold(), n))
            fingerprint = fingerprint_for([selectors, include_disabled, "facet", facet, names])
            offset = page_offset(cursor, fingerprint, len(names))
            result.update(facet=facet, total_facet_values=len(names),
                          columns=["value", "device_count"])
            return append_page(result, "entries", [[n, counter[n]] for n in names],
                               offset, limit, fingerprint)
        fingerprint = fingerprint_for([selectors, include_disabled, format, [m.device.name for m in matches]])
        offset = page_offset(cursor, fingerprint, len(matches))
        result.update(facets=facet_preview(counts), reading_value_format=["value", "fhem_timestamp"])
        if format == "compact":
            result["columns"] = COMPACT_COLUMNS
        # Build only the requested slice, not the full set of device payloads.
        # The page helper needs the logical total for pagination.
        key = "devices" if format == "compact" else "matches"
        result[key] = []
        result.update(count=0, truncated=offset < len(matches), next_cursor=None)
        for m in matches[offset:offset + limit]:
            entry = m.compact_result() if format == "compact" else m.result()
            result[key].append(entry)
            end = offset + len(result[key])
            result.update(count=len(result[key]), truncated=end < len(matches),
                          next_cursor=f"{fingerprint}:{end}" if end < len(matches) else None)
            if size(result) > MAX_OUTPUT_BYTES:
                result[key].pop()
                break
        count = len(result[key])
        end = offset + count
        result.update(count=count, truncated=end < len(matches),
                      next_cursor=f"{fingerprint}:{end}" if end < len(matches) else None)
        if (not count and offset < len(matches)) or size(result) > MAX_OUTPUT_BYTES:
            raise ValueError("Live discovery: first matching device exceeds response budget; use exact detail tool")
        return result
