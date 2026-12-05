from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EmptyArgs(StrictModel):
    pass


class RelativePathArgs(StrictModel):
    relative_path: str


class DeviceArgs(RelativePathArgs):
    device_name: str


class ListDevicesArgs(RelativePathArgs):
    format: Literal["full", "table"] = "full"
    include_source: bool = True
    limit: int | None = None
    cursor: str | None = None


class GetDeviceArgs(DeviceArgs):
    format: Literal["full", "compact"] = "full"
    include_source: bool = False
    include_raw: bool = False


class ListGroupsArgs(StrictModel):
    relative_path: str | None = None
    group_name: str | None = None


class ListRoomsArgs(StrictModel):
    relative_path: str | None = None


class ListAttributesArgs(RelativePathArgs):
    device_name: str | None = None


class FindByAttrArgs(RelativePathArgs):
    attribute: str
    value: str | None = None


class FindByTypeArgs(RelativePathArgs):
    device_type: str


class ListConfigSummaryArgs(StrictModel):
    relative_path: str | None = None


class SearchConfigArgs(StrictModel):
    pattern: str
    relative_path: str | None = None


class ValidateConfigArgs(StrictModel):
    relative_path: str | None = None


class GetDeviceFullArgs(StrictModel):
    device_name: str


class ReadLiveConfigHttpArgs(StrictModel):
    base_url: str | None = None
    config_path: str = "fhem.cfg"
    fwcsrf: str | None = None
    timeout_seconds: float = 5.0
    username: str | None = None
    password: str | None = None
    ca_file: str | None = None
    ca_path: str | None = None


class ReadLiveLogHttpArgs(StrictModel):
    base_url: str | None = None
    log_path: str = "./log/fhem-%Y-%m-%d.log"
    fwcsrf: str | None = None
    timeout_seconds: float = 5.0
    username: str | None = None
    password: str | None = None
    ca_file: str | None = None
    ca_path: str | None = None
    contains: str | None = None
    regex: str | None = None
    since: str | None = None
    until: str | None = None
    max_lines: int | None = 500
    ignore_case: bool = False
    response_format: Literal["text", "paged"] = "text"
    cursor: str | None = None
    context_lines: int = 0


class ListLiveLogsHttpArgs(StrictModel):
    base_url: str | None = None
    fwcsrf: str | None = None
    timeout_seconds: float = 5.0
    username: str | None = None
    password: str | None = None
    ca_file: str | None = None
    ca_path: str | None = None


class GetLiveDeviceHttpArgs(ListLiveLogsHttpArgs):
    device_name: str


class CompactLiveDeviceArgs(StrictModel):
    device_name: str = Field(min_length=1, max_length=256, description="Exact FHEM device name from discovery, not an alias")
    attribute_names: list[str] | None = Field(default=None, max_length=50, description="Attribute view: [] returns all visible attributes, or supply exact attribute names. Omit for readings. Follow next_cursor for remaining values or chunks.")
    reading_names: list[str] = Field(default_factory=list, max_length=50, description="Optional exact case-sensitive reading names; empty returns all readings in bounded pages")
    limit: int = Field(default=100, ge=1, le=200, description="Maximum readings or attribute chunks on this page; response size can reduce this")
    cursor: str | None = Field(default=None, max_length=64, description="Use next_cursor with identical device and reading selection")


class SearchLiveDevicesArgs(StrictModel):
    include_disabled: bool = Field(default=False, description="Include devices with disable=1 for diagnostics. Default search excludes them.")
    query: str = Field(default="", max_length=200, description="Search actual device names, aliases, metadata and reading names. Use short terms; all terms must match. Empty lists visible devices.")
    room: str = Field(default="", max_length=200, description="Exact FHEM room assignment. Use this for a known room instead of putting it in query.")
    group: str = Field(default="", max_length=200, description="Exact FHEM group assignment, if known.")
    reading: str = Field(default="", max_length=200, description="Filter by reading name. All terms must match the same name. To find a desired value, select the property here and check its returned value in matched_readings.")
    device_type: str = Field(default="", max_length=200, description="Optional exact FHEM module TYPE")
    limit: int = Field(default=10, ge=1, le=50)
    cursor: str | None = Field(default=None, max_length=64, description="Use next_cursor with identical filters and format or facet")
    format: Literal["full", "compact"] = Field(default="full", description="Use compact for more devices within the context budget; columns describe each row.")
    facet: Literal["reading", "room", "group", "device_type"] | None = Field(default=None, description="Return a paged list of actual values and device counts across ALL matching devices, instead of device rows. Omit for normal search.")


class SearchSemanticReadingsArgs(StrictModel):
    # Exact identifiers, not arbitrary FHEM command fragments or devspecs.
    property: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.-]+$", description="Exact semantic property, e.g. temperature, contactState, handlePosition")
    subject: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.-]+$", description="Exact observed subject, if classified, e.g. domesticHotWater or outdoorAir")
    role: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.-]+$", description="Exact role, e.g. measurement, setpoint or state")
    device_type: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.-]+$", description="Exact FHEM module TYPE")
    room: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^[\w.-]+(?:->[\w.-]+)*$", description="Exact, case-sensitive, whitespace-free FHEM room label, including hierarchy if applicable")
    offset: int = Field(default=0, ge=0, le=999999999, strict=True, description="Use nextOffset with identical selectors; pages are fresh snapshots")
    limit: int = Field(default=10, ge=1, le=50, strict=True)

    @model_validator(mode="after")
    def validate_selectors(self) -> "SearchSemanticReadingsArgs":
        if self.property is None and self.subject is None and self.role is None:
            raise ValueError("At least one of property, subject or role is required")
        return self


class ActiveRuntimeHttpArgs(StrictModel):
    device_name: str
    fwcsrf: str | None = None
    timeout_seconds: float = 5.0
    username: str | None = None
    password: str | None = None
    ca_file: str | None = None
    ca_path: str | None = None


class RunLiveGetHttpArgs(ActiveRuntimeHttpArgs):
    get_parameters: str


class RunLiveSetHttpArgs(ActiveRuntimeHttpArgs):
    set_parameters: str


class ObserveLiveEventsHttpArgs(StrictModel):
    base_url: str | None = None
    duration_seconds: int = 10
    event_monitor_filter: str = ".*"
    device_regex: str | None = None
    event_regex: str | None = None
    max_events: int = 500
    fwcsrf: str | None = None
    timeout_seconds: float = 5.0
    username: str | None = None
    password: str | None = None
    ca_file: str | None = None
    ca_path: str | None = None


TOOL_DEFINITIONS: dict[str, tuple[str, type[BaseModel]]] = {
    "list_config_files": ("List all .cfg files under config root", EmptyArgs),
    "read_config_file": ("Read one config file", RelativePathArgs),
    "read_live_config_http": ("Read one live FHEM config via HTTP cmd=style edit", ReadLiveConfigHttpArgs),
    "read_live_log_http": ("Read live FHEM log via HTTP with optional filters", ReadLiveLogHttpArgs),
    "list_live_logs_http": ("List live FHEM logs via HTTP jsonlist2 TYPE=FileLog", ListLiveLogsHttpArgs),
    "search_live_devices": (
        "Discover live devices and readings. Use short query terms for names, aliases and metadata or reading tokens. "
        "Use structured room/group/reading filters for area or property searches. "
        "For name or alias searches without a reading filter, device_state gives the device’s own state reading and timestamp when available. "
        "Each matched_readings entry gives a value and timestamp from the device in that row. "
        "A reference to another device in a reading name establishes no state for the referenced device. "
        "If a relevant device lists a property only in reading_names (other_reading_names in compact rows), "
        "search again with that name as the reading filter to retrieve its value. "
        "Use compact format for broad searches. Facets cover all matches; explore names with facet=reading/room/group/device_type. "
        "Ranking reflects lexical evidence. Follow next_cursor or refine a truncated search. Use exact names for detail queries.",
        SearchLiveDevicesArgs,
    ),
    "search_semantic_readings": (
        "Discover classified reading metadata from the operator-configured FHEM SemanticLayer via its dedicated semanticSearch command. "
        "Use exact case-sensitive semantic selectors, not natural-language queries. For a measured temperature "
        "use property=temperature and role=measurement; distinguish the subject from the property when known. "
        "All filters are ANDed. Results are reading identities and source-backed metadata, NOT current values. "
        "Read exact returned device and point.reading with get_live_device_compact for the current value/time. "
        "Disabled devices may be present; inspect attributes.disable. Follow nextOffset for remaining matches. "
        "No matches does not prove absence: semantic classification is incomplete; use search_live_devices "
        "for unknown selectors or unclassified data. Each page is a new FHEM snapshot.",
        SearchSemanticReadingsArgs,
    ),
    "get_live_device_compact": ("Read details for one exact FHEM device. Each reading contains value (reading content) and fhem_updated_at (FHEM update time). Optional exact reading names; bounded pages with explicit missing names and truncation. No command catalogs or raw definitions.", CompactLiveDeviceArgs),
    "get_live_device_http": ("Get one authoritative live FHEM device snapshot via HTTP jsonlist2", GetLiveDeviceHttpArgs),
    "run_live_get_http": ("Phase 2: run one device-specific FHEM GET when globally enabled", RunLiveGetHttpArgs),
    "run_live_set_http": ("Phase 2: run one device-specific FHEM SET when globally enabled", RunLiveSetHttpArgs),
    "observe_live_events_http": ("Observe the FHEMWEB Event Monitor via bounded HTTP raw event longpoll", ObserveLiveEventsHttpArgs),
    "list_devices": ("List saved devices from a .cfg path or relative_path=configdb; supports table output and pagination", ListDevicesArgs),
    "get_device": ("Get saved device from a .cfg path or relative_path=configdb; supports compact output", GetDeviceArgs),
    "list_groups": ("List saved group assignments; relative_path=configdb selects database", ListGroupsArgs),
    "list_rooms": ("List saved room assignments; relative_path=configdb selects database", ListRoomsArgs),
    "list_attributes": ("List saved attributes for one or all devices; relative_path=configdb selects database", ListAttributesArgs),
    "find_devices_by_attr": ("Find saved devices by attribute/value; relative_path=configdb selects database", FindByAttrArgs),
    "find_devices_by_type": ("Find saved devices by type; relative_path=configdb selects database", FindByTypeArgs),
    "list_includes": ("List include directives and resolved targets", RelativePathArgs),
    "list_config_summary": ("Summarize saved configuration; relative_path=configdb selects database", ListConfigSummaryArgs),
    "search_config": ("Search literal text in saved configuration; relative_path=configdb selects database", SearchConfigArgs),
    "validate_config": ("Basic config validation", ValidateConfigArgs),
    "get_device_full": ("Find one saved device in configured configDB or repo-wide files", GetDeviceFullArgs),
}


def build_tool_list() -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = []
    for name, (description, model) in TOOL_DEFINITIONS.items():
        schema = model.model_json_schema()
        schema.pop("title", None)
        tools.append({"name": name, "description": description, "inputSchema": schema})
    return tools
