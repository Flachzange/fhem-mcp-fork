"""Bounded read-only device details for the operator-bound FHEMWEB endpoint."""
from __future__ import annotations

from hashlib import sha256
import json

from .live_discovery import Inventory, MAX_OUTPUT_BYTES, size

MAX_VALUE_CHARS = 1024
MAX_TIMESTAMP_CHARS = 128
MAX_METADATA_CHARS = 256
MAX_REQUEST_NAMES = 50
MAX_REQUEST_NAME_BYTES = 2048
MAX_NAME_CHARS = 256
DEFAULT_LIMIT = 100
MAX_LIMIT = 200


def validate_selection(reading_names: list[str] | None, limit: int) -> list[str]:
    if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
        raise ValueError("Live details: limit must be between 1 and 200")
    if reading_names is None:
        return []
    if not isinstance(reading_names, list) or len(reading_names) > MAX_REQUEST_NAMES:
        raise ValueError("Live details: reading_names must contain at most 50 names")
    if any(not isinstance(n, str) or not n or len(n) > MAX_NAME_CHARS for n in reading_names):
        raise ValueError("Live details: reading names must be nonempty strings up to 256 characters")
    if sum(len(n.encode("utf-8")) for n in reading_names) > MAX_REQUEST_NAME_BYTES:
        raise ValueError("Live details: reading_names exceed request size limit")
    return list(dict.fromkeys(reading_names))


def compact_live_device(raw: str, device_name: str, reading_names: list[str],
                        limit: int, cursor: str | None) -> dict:
    inv = Inventory.parse(raw)
    device = next((d for d in inv.devices if d.name == device_name), None)
    result = {
        "source": "live_fhem_http",
        "captured_at_utc": inv.captured_at,
        "name": device_name,
        "found": device is not None,
        "coverage": "Only data visible to the configured FHEMWEB endpoint; reading timestamps may be old.",
    }
    if device is None:
        if cursor is not None:
            raise ValueError("Live details: device no longer visible; restart query")
        return result

    names = sorted(device.readings, key=lambda n: (n.casefold(), n))
    requested = sorted(reading_names, key=lambda n: (n.casefold(), n))
    selected = [n for n in requested if n in device.readings] if requested else names
    missing = [n for n in requested if n not in device.readings]
    # A fresh page may have new values; require stable selected identities,
    # not identical values. The selection itself is also bound to the cursor.
    fingerprint = sha256(json.dumps([device_name, requested, selected, missing],
                                    ensure_ascii=False).encode("utf-8")).hexdigest()[:24]
    offset = 0
    if cursor is not None:
        prefix, sep, position = cursor.rpartition(":")
        if (not sep or prefix != fingerprint or not position.isascii()
                or not position.isdecimal() or len(position) > 8):
            raise ValueError("Live details: invalid or stale cursor; restart query")
        offset = int(position)
        if offset >= len(selected):
            raise ValueError("Live details: cursor outside selected readings")

    metadata = {}
    truncated_metadata = []
    for key, value in device.attributes.items():
        metadata[key] = value[:MAX_METADATA_CHARS]
        if len(value) > MAX_METADATA_CHARS:
            truncated_metadata.append(key)
    result.update({
        "type": device.device_type,
        "metadata": metadata,
        "truncated_metadata": truncated_metadata,
        "reading_count": len(names),
        "selected_reading_count": len(selected),
        "missing_readings": missing,
        "readings": {},
        "reading_value_format": ["value", "fhem_timestamp"],
        "truncated_readings": {},
        "count": 0,
        "omitted_reading_count": len(names),
        "remaining_selected_count": len(selected) - offset,
        "truncated": False,
        "next_cursor": None,
        "limits": {"response_bytes": MAX_OUTPUT_BYTES, "value_chars": MAX_VALUE_CHARS,
                   "timestamp_chars": MAX_TIMESTAMP_CHARS, "metadata_chars": MAX_METADATA_CHARS},
    })
    # Account for metadata/missing-name overhead as well as readings. All
    # page counters and cursor are included in the exact serialization bound.
    for name in selected[offset:offset + limit]:
        value, timestamp = device.readings[name]
        clipped = [value[:MAX_VALUE_CHARS] if value is not None else None,
                   timestamp[:MAX_TIMESTAMP_CHARS] if timestamp is not None else None]
        truncation = {}
        if value is not None and len(value) > MAX_VALUE_CHARS:
            truncation["value_chars"] = len(value)
        if timestamp is not None and len(timestamp) > MAX_TIMESTAMP_CHARS:
            truncation["timestamp_chars"] = len(timestamp)
        result["readings"][name] = clipped
        if truncation:
            result["truncated_readings"][name] = truncation
        count = len(result["readings"])
        end = offset + count
        result.update(count=count, omitted_reading_count=len(names) - count,
                      remaining_selected_count=len(selected) - end,
                      truncated=end < len(selected),
                      next_cursor=f"{fingerprint}:{end}" if end < len(selected) else None)
        if size(result) > MAX_OUTPUT_BYTES:
            del result["readings"][name]
            result["truncated_readings"].pop(name, None)
            break
    count = len(result["readings"])
    end = offset + count
    result.update(count=count, omitted_reading_count=len(names) - count,
                  remaining_selected_count=len(selected) - end,
                  truncated=end < len(selected),
                  next_cursor=f"{fingerprint}:{end}" if end < len(selected) else None)
    if (count == 0 and end < len(selected)) or size(result) > MAX_OUTPUT_BYTES:
        raise ValueError("Live details: response budget exceeded; use fewer exact reading names or full detail tool")
    return result
