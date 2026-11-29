# Fork roadmap

The fork supports a fully local read-only FHEM assistant on TrueNAS. The existing Signalbot, n8n AI Agent and Lemonade inference architecture stays in place. The MCP server owns data discovery and deterministic retrieval; the LLM owns interpretation.

## Planned work
1. [#2](https://github.com/Flachzange/fhem-mcp-fork/issues/2) — Establish development principles, branches and tests.
2. [#3](https://github.com/Flachzange/fhem-mcp-fork/issues/3) — Publish fork-owned multi-architecture container images.
3. [#4](https://github.com/Flachzange/fhem-mcp-fork/issues/4) — Add an opt-in configDB source adapter (MariaDB first; confirm actual schema/version ordering before implementing).
4. [#5](https://github.com/Flachzange/fhem-mcp-fork/issues/5) — Add generic live device/reading discovery, with bounded results, match evidence, exact identities and optional short-lived inventory caching. Current values always come from live FHEM, not saved configuration.
5. [#6](https://github.com/Flachzange/fhem-mcp-fork/issues/6) — Add compact live detail output without breaking existing full responses.
6. [#7](https://github.com/Flachzange/fhem-mcp-fork/issues/7) — Add a read-only DbLog history adapter (confirm actual schema, indexes and logging coverage).
7. [#8](https://github.com/Flachzange/fhem-mcp-fork/issues/8) — Expose explicit configuration references and automation evidence, distinguishing inference from observed facts.
8. [#9](https://github.com/Flachzange/fhem-mcp-fork/issues/9) — Validate the fork alongside the original server, then replace the n8n search/detail subworkflows only after acceptance.

## Acceptance fixtures

- Wind direction: discover actual reading names even if the device name does not contain the measurement; rank reading evidence above name-only visualization hits.
- Buderus: distinguish WaterTemp, room temperature and setpoints, and interpret trends from actual readings.
- Tikki: resolve an alias, return arbitrary readings and distinguish an update timestamp from an event timestamp.
- Windows/contacts: retain actual values; distinguish semantic interpretation from deterministic filters.
- Large or ambiguous results: bounded responses, explicit pagination/truncation and failure handling.

## Deployment

Feature branches target testing; testing publishes the testing and SHA tags. main publishes stable version, latest and SHA tags. Use the fork image with a separate service identity during evaluation; keep the existing production MCP and n8n workflows until acceptance. No native TrueNAS OS changes. Keep production FHEM read-only, with active GET/SET disabled.

Database credentials are configured by the operator and never included in the repository. Use SELECT-only accounts, no arbitrary SQL tool. Database schema and deployment configuration remain to be confirmed. Dependency updates require a reviewed synchronized version bump; no automated partial version bump.
