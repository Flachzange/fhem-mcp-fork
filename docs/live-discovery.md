# Live device and reading discovery

The additive read-only MCP tool `search_live_devices` uses the FHEMWEB endpoint configured by the operator with `--active-runtime-base-url`. It issues the fixed command `jsonlist2 .*` (with CSRF handling and redirects disabled). Search parameters never enter FHEM commands. Existing tools are unchanged. The configDB adapter remains available for saved definitions and automations; it is not used as an authoritative source of live readings.

Arguments (all optional):
- query: text terms across device name, alias, room, group, module TYPE, model, subType, deviceTypes, comment and actual reading names. All terms must match somewhere; case-insensitive exact identifier or complete token matching, with separator and camelCase splitting. Arbitrary prefixes/substrings are not matched (e.g. wind does not match Window). No hardcoded capabilities or synonyms.
- All discovery selectors compare German umlauts and their spellings ae/oe/ue equivalently in both directions, including within compound identifiers. Names and values in results keep their FHEM spelling. A literal device name ranks first.
- room / group: one exact assignment per filter.
- reading: reading-name terms, all on the same reading; requires an actual matching reading.
- include_disabled: defaults to false. A device with the exact FHEM attribute `disable=1` is excluded before ranking, counts, facets and pagination. Set true to include it for diagnostics. Direct detail lookup remains available by exact name.
- device_type: exact module TYPE.
- limit: 1–50, default 10.
- cursor: next_cursor from an identical search (same format/facet and filters).
- format: full (default, existing per-device object schema) or compact (columns and device rows).
- facet: reading, room, group or device_type; return paged distinct actual values and device counts instead of device rows.

Examples:
- {"query":"wind"}
- {"query":"wind direction","reading":"wind"}
- {"query":"WaterTemp"}
- {"query":"cat"}
- {"room":"Basement","reading":"temperature"}

Ranking is lexical, not semantic: literal/normalized identity first; then exact explicit reading filter, exact query field (reading or metadata including individual room/group assignments), all query tokens in one field, then tokens across fields. Only among non-exact single-field token matches, prefer a match with reading evidence over a name-only match. No module or freshness exclusions. match_quality labels the strongest tier. Exact evidence is appended to the existing bounded evidence list when available. Matching readings retain original value/timestamp pairs; when no reading matches, a bounded list of available reading names is shown. Use get_live_device_compact for exact device details. No hardcoded capabilities, reading mappings or synonyms.

Every device page includes a bounded facets summary across the entire matched device set, before pagination. Each facet has distinct, entries ([value, device_count]), and omitted counts. The preview alternates frequent and uncommon names, deterministically; it is not a semantic ranking and does not guarantee any particular value appears. Reading counts include each device once, and count all its reading names, not just matching readings. Rooms/groups count distinct literal assignments per device. A facet-only request such as {"query":"Example","facet":"reading","limit":50} returns alphabetical pages of all actual names and counts; use next_cursor with unchanged selectors and facet. Device and facet cursors cannot be interchanged. Facet cursors are bound to the ordered facet value names; counts can change between snapshots.

Compact output contains columns and devices instead of matches. Each row has the documented columns in order; matched_readings is a map from exact names to value/timestamp pairs; other_reading_names is only populated when there are no matched readings. Names for matched readings are the keys of matched_readings. Omissions contains the same nonzero omission counts and truncation lists as full output; absent omission keys mean zero/none. The matched reading count is the number of keys plus omitted_matched_readings. Metadata null means not present in the projected fields. The full response remains default, with additive match_quality and facets fields and revised ordering. The entire payload (including facet previews and cursor) stays within 12,000 UTF-8 bytes; facet previews use at most 2,000 bytes. Large responses may yield fewer rows than limit. No claim of completeness beyond the configured endpoint.

Response includes source, coverage, snapshot capture time and age, number scanned, number matched, pagination, and per-device evidence, reading names and matching values. Omission counts and truncated values are explicit. A zero result only describes the visible endpoint and the actual search terms, not proof that data does not exist. Hidden, ignored and unauthorized devices/readings may be absent. Reading timestamps may be old even in a fresh snapshot.

The server caches only projected inventory for 5 seconds per process; errors never fall back to stale snapshots. Pages may use a refreshed snapshot; the cursor is rejected if the query or ordered matched identities change. Values may therefore change across pages. HTTP responses are capped at 32 MiB / 20,000 devices, with 15-second per-request socket timeout; output is bounded to approximately 12 KiB and 50 rows. Oversized or inconsistent inventories are rejected explicitly, not silently treated as complete. Full jsonlist2 also obtains command catalogs internally in FHEM, which are discarded by discovery; actual runtime cost must be assessed on large installations.

The new tool uses the existing bound FHEMWEB endpoint without caller-provided credentials. It assumes the operator's read-only endpoint is accessible from the container (as in the existing local deployment); authenticated endpoints are not supported by this new tool yet.

Device rows include the total visible attribute count, bounded values for matched metadata attributes, and the disable attribute when present. Retrieve additional attributes with get_live_device_compact and attribute_names.
