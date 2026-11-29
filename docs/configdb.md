# Read-only configDB source

Optional MariaDB/MySQL source for saved configuration. The existing file-based tools and live HTTP tools remain available. No FHEM commands or SQL are executed from tool arguments. Credentials are configured only by the operator.

## Configuration

Set environment variables on the MCP container (not the n8n agent):

| Variable | Value |
| --- | --- |
| FHEM_MCP_CONFIGDB_HOST | MariaDB hostname/IP; omit to disable |
| FHEM_MCP_CONFIGDB_PORT | Default 3306 |
| FHEM_MCP_CONFIGDB_DATABASE | Default configDB |
| FHEM_MCP_CONFIGDB_USER | Dedicated read-only account |
| FHEM_MCP_CONFIGDB_PASSWORD | Password (or password file, not both) |
| FHEM_MCP_CONFIGDB_PASSWORD_FILE | Path to mounted read-only password file |

Retain existing --config-root and HTTP endpoint. With mcp-proxy 0.12.0, add `--pass-environment` **before** the `--` separator in the proxy command to pass container environment variables to the MCP subprocess. The fork's sample Compose already includes this option. Use a restricted database account with SELECT on configDB.fhemconfig and configDB.fhemversions only, scoped to the allowed client host. Do not grant write privileges, file access or access to fhemstate, saved files or DbLog for this adapter. No schema changes or writes are required.

## Existing tools

Use the literal source selector `relative_path: "configdb"` with list_devices, get_device, list_attributes, find_devices_by_attr, find_devices_by_type, list_rooms, list_groups, list_config_summary and search_config. Tools with optional relative_path default to configDB when enabled; get_device_full also selects configDB when enabled. Explicit .cfg paths retain the original file behavior. list_config_files, read_config_file, list_includes and validate_config remain file operations; no virtual file paths are invented.

Examples:

- list_config_summary: {"relative_path":"configdb"}
- list_devices: {"relative_path":"configdb","format":"table","include_source":false,"limit":50}
- get_device: {"relative_path":"configdb","device_name":"Buderus","format":"compact"}
- search_config: {"relative_path":"configdb","pattern":"WaterTemp"}

Database responses include metadata identifying the saved version and UUID; source positions identify actual row ordinals. list_devices pages use a version-bound cursor. Search is literal and case-sensitive, includes full stored command text where within limits, and explicitly reports truncation. Other oversized responses fail explicitly rather than returning misleading partial output. The adapter reads at most 50,000 rows / 16 MiB of row data per call and bounds tool outputs to 48,000 UTF-8 bytes. The snapshot query is a fixed parameterized SELECT in a read-only transaction.

The saved config is selected by fhemversions.VERSION=0 joined by VERSIONUUID, ordered by fhemconfig.VERSION (row ordinal). This is **not** necessarily the running configuration (unsaved changes or rescue mode). Stored definitions and attributes are preserved, including multiline values and FHEM escaping; no FHEM/Perl is evaluated. Non-define/attr commands and orphan attributes are counted as unmodeled evidence; use search_config for their stored text. Current readings, state and history are outside this adapter.

Reference: https://github.com/mhop/fhem-mirror/blob/master/fhem/configDB.pm (cfgDB_SaveCfg, _cfgDB_InsertLine, _cfgDB_ReadCfg).
