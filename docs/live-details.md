# Compact live device details

`get_live_device_compact` is an additive read-only tool for the operator-configured `--active-runtime-base-url`. No endpoint, credentials, FHEM commands or expressions are accepted from the caller. Each call makes a fresh passive `jsonlist2 <literal-device-name>` request with CSRF handling and redirect rejection; no cached search values or configDB state are used. Only the exact named device is returned. The same literal-name restrictions as the existing HTTP tool apply.

Examples:
- {"device_name":"ExampleSensor"}
- {"device_name":"ExampleSensor","reading_names":["temperature","state"]}
- {"device_name":"ExampleSensor","limit":20}

`reading_names` contains exact case-sensitive names, not patterns. Unknown names are listed in missing_readings (not silently discarded). Empty or omitted selection means all visible readings, ordered deterministically. Alias resolution is performed via search_live_devices before this call. A missing device returns found=false, which only describes visibility from the configured endpoint.

Each entry of `readings` contains the original FHEM reading content in `value` and its FHEM update time in `fhem_updated_at`. Both fields preserve strings, empty strings and null. For example, a reading whose content is itself a timestamp can look like this:

```json
{"readings":{"example":{"value":"2026-01-01 09:15:00","fhem_updated_at":"2026-01-01 11:30:00"}}}
```

Migration from 0.15.0 to 1.0.0: change positional access from `reading[0]` to `reading["value"]` and from `reading[1]` to `reading["fhem_updated_at"]`. Compact detail responses no longer include `reading_value_format`.

The response includes source, UTC capture time, TYPE, bounded generic metadata (alias, room, group, model, subType, deviceTypes, comment, disable when present), count, total visible reading_count, selected_reading_count, omitted_reading_count (all visible names not returned on this page), missing_readings and remaining_selected_count (after this page). A true truncated flag means more selected readings exist; follow next_cursor with the same device and selection. Each page is fresh, so values may change; a cursor is invalidated if the selected reading identities or missing-name set change. Reading timestamps are FHEM's own, not the snapshot capture time.

Limits: 32 MiB raw HTTP response, 15-second socket timeout per request, 12,000 UTF-8 bytes per successful detail payload, 100 readings per page by default (1–200), maximum 50 exact requested names / 2,048 combined UTF-8 bytes, each up to 256 characters. A long value or timestamp is clipped at 1,024 / 128 characters with original lengths in truncated_readings; metadata is clipped at 256 characters and listed in truncated_metadata. The full value remains available through the original full tool, subject to its existing behavior. Page limits never silently omit an oversized first selected entry; errors are explicit.

Raw internals, definitions, possible sets and possible attributes are excluded. FHEM still generates its full jsonlist2 response internally. This is not a credential-redaction mechanism: authorized reading values and selected metadata may themselves contain sensitive data. Use FHEMWEB authorization to restrict the data accessible to agents. As with discovery, the new tool assumes an operator-bound accessible endpoint without caller-supplied authentication. Existing get_live_device_http and saved configuration tools are unchanged, including their original schemas and full responses.

CLI: fhem-mcp --config-root /config --active-runtime-base-url http://fhem.example/fhem get_live_device_compact ExampleSensor --reading temperature --reading state

## Attributes

Omit `attribute_names` for the regular readings view. Pass `"attribute_names":[]` to enumerate every visible attribute or supply exact case-sensitive names such as `["disable","room"]`. Use a separate call for readings. The CLI equivalent is `--attributes` optionally followed by exact names.

Attribute pages include the total attribute count, selected count, missing names, and entries with name, value, character offset and original character length. Long values continue in chunks of up to 1,024 characters. Follow next_cursor with the same selection to reconstruct the full value. A change to a selected value invalidates the cursor. Direct lookups also work for disabled devices. Readings on those devices can reflect their last recorded state.
