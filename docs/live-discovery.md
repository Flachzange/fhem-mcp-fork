# Live device and reading discovery

The additive read-only MCP tool `search_live_devices` uses the FHEMWEB endpoint configured by the operator with `--active-runtime-base-url`. It issues the fixed command `jsonlist2 .*` (with CSRF handling and redirects disabled). Search parameters never enter FHEM commands. Existing tools are unchanged. The configDB adapter remains available for saved definitions and automations; it is not used as an authoritative source of live readings.

Arguments (all optional):
- query: text terms across device name, alias, room, group, module TYPE, model, subType, deviceTypes, comment and actual reading names. All terms must match somewhere; case-insensitive exact identifier or complete token matching, with separator and camelCase splitting. Arbitrary prefixes/substrings are not matched (e.g. wind does not match Window). No hardcoded capabilities or synonyms.
- room / group: one exact assignment per filter.
- reading: reading-name terms, all on the same reading; requires an actual matching reading.
- device_type: exact module TYPE.
- limit: 1–50, default 10.
- cursor: next_cursor from an identical search.

Examples:
- {"query":"wind"}
- {"query":"wind direction","reading":"wind"}
- {"query":"WaterTemp"}
- {"query":"cat"}
- {"room":"Basement","reading":"temperature"}

An exact device name or alias ranks first; actual reading hits rank above non-exact metadata-only hits. With an explicit reading filter, exact reading identifiers rank above composite reading names within the reading-match tier, regardless of module type. A device may match several fields. Reading-name matches return values and original FHEM timestamps, not inferred units or measurement interpretations. When readings match, only their bounded list of names and values is returned; unrelated names are counted as omitted. Device identity and other matches without reading evidence retain a bounded list of available names; use get_live_device_http for full details. German/English synonym inference belongs to the LLM; try alternative short terms, not a mandatory taxonomy.

Response includes source, coverage, snapshot capture time and age, number scanned, number matched, pagination, and per-device evidence, reading names and matching values. Omission counts and truncated values are explicit. A zero result only describes the visible endpoint and the actual search terms, not proof that data does not exist. Hidden, ignored and unauthorized devices/readings may be absent. Reading timestamps may be old even in a fresh snapshot.

The server caches only projected inventory for 5 seconds per process; errors never fall back to stale snapshots. Pages may use a refreshed snapshot; the cursor is rejected if the query or ordered matched identities change. Values may therefore change across pages. HTTP responses are capped at 32 MiB / 20,000 devices, with 15-second per-request socket timeout; output is bounded to approximately 12 KiB and 50 rows. Oversized or inconsistent inventories are rejected explicitly, not silently treated as complete. Full jsonlist2 also obtains command catalogs internally in FHEM, which are discarded by discovery; actual runtime cost must be assessed on large installations.

The new tool uses the existing bound FHEMWEB endpoint without caller-provided credentials. It assumes the operator's read-only endpoint is accessible from the container (as in the existing local deployment); authenticated endpoints are not supported by this new tool yet.
