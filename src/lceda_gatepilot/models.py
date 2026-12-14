"""Core data structures for LCEDA-GatePilot (V3 snapshots, DFM findings, reviews, handoff)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class V3Record:
    """Single parsed line inside a V3 log file (.esch2/.epcb2/.epan2)."""

    line_no: int
    raw_line: str
    rec_type: str
    rec_id: str
    ticket: int
    payload: Any  # dict | str | None (None means deleted/empty)
    deleted: bool
    doc_index: int


@dataclass
class V3DocScope:
    """One DOCHEAD block inside a V3 file."""

    doc_index: int
    doc_type: str
    uuid: str
    title: str
    client: str
    start_line: int
    end_line: int
    header_payload: dict[str, Any] = field(default_factory=dict)
    records: list[V3Record] = field(default_factory=list)
    active_records: dict[tuple[str, str], V3Record] = field(default_factory=dict)
    deleted_doc: bool = False
    unknown_types: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    max_ticket: int = 0


@dataclass
class LayerInfo:
    layer_id: int
    layer_type: str
    layer_name: str
    use: bool = True
    is_plane: bool = False


@dataclass
class PadInfo:
    pad_id: str
    num: str
    comp_id: str
    designator: str
    layer_id: int
    x_mm: float
    y_mm: float
    width_mm: float
    height_mm: float
    angle_deg: float
    pad_type: str
    net: str = ""
    plated: bool = True
    hole_width_mm: float | None = None
    hole_height_mm: float | None = None
    hole_type: str | None = None
    hole_x_mm: float | None = None
    hole_y_mm: float | None = None
    hole_angle_deg: float | None = None
    top_solder_exp_mm: float | None = None
    bottom_solder_exp_mm: float | None = None
    source_file: str = ""
    source_doc_uuid: str = ""
    source_ticket: int = 0


@dataclass
class ViaInfo:
    via_id: str
    x_mm: float
    y_mm: float
    hole_mm: float
    diameter_mm: float
    net: str = ""
    via_type: str = "NORMAL"
    top_solder_exp_mm: float | None = None
    bottom_solder_exp_mm: float | None = None
    tented_top: bool = True
    tented_bottom: bool = True
    rule_name: str = ""
    source_file: str = ""
    source_doc_uuid: str = ""
    source_ticket: int = 0


@dataclass
class TrackInfo:
    track_id: str
    layer_id: int
    x1_mm: float
    y1_mm: float
    x2_mm: float
    y2_mm: float
    width_mm: float
    net: str = ""
    source_file: str = ""
    source_doc_uuid: str = ""
    source_ticket: int = 0


@dataclass
class PourPolygon:
    """One filled copper island: outer boundary minus interior void holes (all in mm)."""

    outer: list[tuple[float, float]] = field(default_factory=list)
    holes: list[list[tuple[float, float]]] = field(default_factory=list)


@dataclass
class PourInfo:
    pour_id: str
    layer_id: int
    name: str
    net: str
    pour_ticket: int
    poured_ticket: int | None
    stale_poured: bool
    outline_pts_mm: list[tuple[float, float]] = field(default_factory=list)
    fill_polygons_mm: list[list[tuple[float, float]]] = field(default_factory=list)
    fill_regions: list[PourPolygon] = field(default_factory=list)
    source_file: str = ""
    source_doc_uuid: str = ""


@dataclass
class RegionInfo:
    region_id: str
    layer_id: int
    region_type: str
    name: str
    prohibit_types: list[str] = field(default_factory=list)
    polygon_mm: list[tuple[float, float]] = field(default_factory=list)
    is_rf_keepout: bool = False
    source_file: str = ""
    source_doc_uuid: str = ""
    source_ticket: int = 0


@dataclass
class HoleInfo:
    hole_id: str
    kind: str  # NPTH_PAD | NPTH_SLOT | OUTLINE_CUTOUT | NPTH_LOCATOR
    x_mm: float
    y_mm: float
    width_mm: float
    height_mm: float
    hole_type: str
    angle_deg: float = 0.0
    comp_id: str = ""
    designator: str = ""
    own_copper_d_mm: float = 0.0
    source_file: str = ""
    source_doc_uuid: str = ""
    source_ticket: int = 0


@dataclass
class SilkItem:
    item_id: str
    origin: str  # board_string | board_line | board_attr_designator | footprint_silk | footprint_text
    layer_id: int
    kind: str  # segment | polyline | text_box
    text: str = ""
    x_mm: float = 0.0
    y_mm: float = 0.0
    x2_mm: float = 0.0
    y2_mm: float = 0.0
    points_mm: list[tuple[float, float]] = field(default_factory=list)
    width_mm: float = 0.15
    height_mm: float = 0.0
    angle_deg: float = 0.0
    text_origin: str = "CENTER_MIDDLE"
    comp_id: str = ""
    designator: str = ""
    editable_board_level: bool = False
    attr_key: str = ""
    source_file: str = ""
    source_doc_uuid: str = ""
    source_ticket: int = 0


@dataclass
class ComponentInfo:
    comp_id: str
    designator: str
    layer_id: int
    side: str  # TOP | BOTTOM
    x_mm: float
    y_mm: float
    angle_deg: float
    footprint_uuid: str = ""
    footprint_name: str = ""
    device_uuid: str = ""
    device_name: str = ""
    supplier_part: str = ""
    manufacturer_part: str = ""
    supplier: str = ""
    value: str = ""
    dnp: bool = False
    exclude_from_bom: bool = False
    pads: list[PadInfo] = field(default_factory=list)
    raw_attrs: dict[str, str] = field(default_factory=dict)
    designator_attr_id: str = ""
    source_file: str = ""
    source_doc_uuid: str = ""
    source_ticket: int = 0


@dataclass
class SchematicComponentSummary:
    comp_id: str
    designator: str
    device_uuid: str
    device_name: str
    supplier_part: str
    manufacturer_part: str
    value: str
    dnp: bool
    exclude_from_bom: bool
    source_file: str
    attr_ids: dict[str, str] = field(default_factory=dict)


@dataclass
class ProjectSnapshot:
    project_name: str
    project_dir: str
    eprj3_file: str
    pcb_file: str | None
    sch_files: list[str] = field(default_factory=list)
    format_version: str = ""
    layers: dict[int, LayerInfo] = field(default_factory=dict)
    board_outline_mm: list[tuple[float, float]] = field(default_factory=list)
    board_bbox_mm: tuple[float, float, float, float] | None = None
    components: list[ComponentInfo] = field(default_factory=list)
    vias: list[ViaInfo] = field(default_factory=list)
    tracks: list[TrackInfo] = field(default_factory=list)
    pours: list[PourInfo] = field(default_factory=list)
    regions: list[RegionInfo] = field(default_factory=list)
    holes: list[HoleInfo] = field(default_factory=list)
    board_pads: list[PadInfo] = field(default_factory=list)
    silk_items: list[SilkItem] = field(default_factory=list)
    nets: dict[str, list[str]] = field(default_factory=dict)
    sch_components: list[SchematicComponentSummary] = field(default_factory=list)
    unknown_record_counts: dict[str, int] = field(default_factory=dict)
    skipped_record_counts: dict[str, int] = field(default_factory=dict)
    unresolved_footprints: list[str] = field(default_factory=list)
    parse_errors: list[str] = field(default_factory=list)
    replay_warnings: list[str] = field(default_factory=list)
    replay_conflicts: list[str] = field(default_factory=list)
    max_ticket_pcb: int = 0
    project_tree_sha256: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
