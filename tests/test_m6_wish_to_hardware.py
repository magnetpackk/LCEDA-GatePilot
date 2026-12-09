from __future__ import annotations

import codecs
import csv
import json
import os
import re
import shutil
from pathlib import Path

import pytest

from lceda_gatepilot import scaffold as scaffold_module
from lceda_gatepilot.bom_pack import generate_bom_pack
from lceda_gatepilot.cli import main as cli_main
from lceda_gatepilot.dfm_engine import RuleProfile, run_dfm_checks
from lceda_gatepilot.eda_bridge import EdaBridge
from lceda_gatepilot.enclosure import generate_enclosure
from lceda_gatepilot.eprj3_parser import parse_eprj3_project
from lceda_gatepilot.geometry import dist_point_to_segment, pad_polygon, point_in_polygon
from lceda_gatepilot.handoff import generate_handoff
from lceda_gatepilot.scaffold import generate_scaffold
from lceda_gatepilot.wish import run_wish


CASES = Path(__file__).resolve().parents[1] / "cases"
USB_LDO = CASES / "case01_typec_ldo_power"
S31 = CASES / "case03_s31_voice_carrier_4layer"
PROMPT = "我想做一块锂电池供电的蓝牙按键板，PCB 56×82mm，M3 安装孔，预算 95 元。"


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_wish_infers_prompt_and_writes_all_stages(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    workspace = tmp_path / "wish"
    assert cli_main(["wish", "--prompt", PROMPT, "--out-dir", str(workspace)]) == 0
    result = json.loads(capsys.readouterr().out)
    spec = read_json(workspace / "design_spec.json")
    assert spec == result["spec"]
    assert spec["power_mode"] == "battery"
    assert spec["wireless"] == "ble"
    assert (spec["width_mm"], spec["height_mm"]) == (56.0, 82.0)
    assert spec["holes"] == "m3"
    assert spec["budget_cny"] == 95.0
    options = (workspace / "architecture_options.md").read_text(encoding="utf-8")
    assert all(f"`{option}`" in options for option in ("economy", "balanced", "compact"))
    parts = read_json(workspace / "selected_parts.json")
    assert parts["selected_option"] == spec["selected_option"]
    assert parts["parts"]
    stages = read_json(workspace / "project_journey.json")["stages"]
    assert [stage["stage_id"] for stage in stages] == [f"S{i}" for i in range(9)]
    assert [stage["status"] for stage in stages] == ["completed"] * 3 + ["pending"] * 6
    assert [Path(stage["artifacts"][0]).name for stage in stages[:3]] == [
        "design_spec.json", "architecture_options.md", "selected_parts.json",
    ]


def test_wish_refuses_to_overwrite_nonempty_directory(tmp_path: Path) -> None:
    existing = tmp_path / "design_spec.json"
    existing.write_bytes(b"original owner data")
    with pytest.raises(ValueError, match="非空"):
        run_wish(PROMPT, tmp_path)
    assert existing.read_bytes() == b"original owner data"
    assert list(tmp_path.iterdir()) == [existing]


def test_wish_infers_decimal_budget_as_entered(tmp_path: Path) -> None:
    result = run_wish("USB 离线按键板，预算 95.50 元", tmp_path / "wish")
    assert read_json(Path(result.spec_path))["budget_cny"] == 95.5


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -1.0], ids=["nan", "infinity", "negative"])
def test_wish_rejects_invalid_dimensions_and_budget(tmp_path: Path, value: float) -> None:
    for field in ("width_mm", "height_mm", "budget_cny"):
        out_dir = tmp_path / field
        with pytest.raises(ValueError, match="有限正数"):
            run_wish(PROMPT, out_dir, **{field: value})
        assert not out_dir.exists()


def test_scaffold_refuses_project_name_with_path(tmp_path: Path) -> None:
    project_name = tmp_path / "existing"
    external_project = project_name.with_suffix(".eprj3")
    external_project.write_bytes(b"original project")
    with pytest.raises(ValueError, match="工程名称"):
        generate_scaffold(out_dir=tmp_path / "out", project_name=str(project_name), run_cli_validate=False)
    assert external_project.read_bytes() == b"original project"


@pytest.mark.parametrize("width, height", [(56.0, 82.0), (10.0, 12.0)], ids=["requested-size", "auto-expanded"])
def test_scaffold_validates_real_board_and_copper_clearance(tmp_path: Path, width: float, height: float) -> None:
    result = generate_scaffold(
        out_dir=tmp_path / "scaffold", template="usb_ldo", width_mm=width, height_mm=height, holes="m2",
        run_cli_validate=False,
    )
    project = Path(result.project_dir)
    assert list(project.glob("*.eprj3"))
    reports = EdaBridge().validate_project(project)
    assert {Path(report.file_path).suffix for report in reports} >= {".esch2", ".epcb2"}
    assert all(report.ok and report.errors == 0 for report in reports), reports

    snap = parse_eprj3_project(project)
    assert not snap.parse_errors
    assert snap.board_bbox_mm is not None
    x0, y0, x1, y1 = snap.board_bbox_mm
    measured_size = (x1 - x0, y1 - y0)
    assert measured_size == pytest.approx(result.actual_size_mm, abs=0.01)
    if width == 56.0:
        assert measured_size == pytest.approx((56.0, 82.0), abs=0.01)
        holes = [hole for hole in snap.holes if hole.kind == "NPTH_PAD"]
        expected_positions = [(3.5, 3.5), (3.5, 78.5), (52.5, 3.5), (52.5, 78.5)]
        assert sorted((round(h.x_mm, 3), round(h.y_mm, 3)) for h in holes) == expected_positions
        for hole in holes:
            assert (hole.width_mm, hole.height_mm) == pytest.approx((2.2, 2.2), abs=0.001)
        assert all(hole.status == "placed" and hole.min_clearance_mm >= 0.35 for hole in result.holes_placed)
        gate = run_dfm_checks(snap, RuleProfile(npth_copper_warn_mm=0.35)).gates["G4_NPTH_CLEARANCE"]
        assert gate.status == "PASS", gate.findings
    else:
        assert measured_size[0] > width and measured_size[1] > height
        assert any("外扩" in warning and "焊盘/走线" in warning for warning in result.warnings)
        outline = snap.board_outline_mm
        assert outline
        edges = list(zip(outline, outline[1:] + outline[:1]))
        for comp in snap.components:
            for pad in comp.pads:
                vertices = pad_polygon(pad.x_mm, pad.y_mm, pad.width_mm, pad.height_mm, pad.angle_deg, pad.pad_type)
                assert all(point_in_polygon(vertex, outline) for vertex in vertices), (comp.designator, pad.num)
        for track in snap.tracks:
            for point in [(track.x1_mm, track.y1_mm), (track.x2_mm, track.y2_mm)]:
                assert point_in_polygon(point, outline), track.track_id
                assert min(dist_point_to_segment(point, a, b) for a, b in edges) >= track.width_mm / 2, track.track_id


@pytest.mark.parametrize(
    "relative_output", [USB_LDO.name, f"{USB_LDO.name}/stage_s3", ".", f"{S31.name}/stage_s3"],
)
def test_scaffold_rejects_template_overlap_even_with_force(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, relative_output: str,
) -> None:
    templates = tmp_path / "templates"
    template = templates / USB_LDO.name
    shutil.copytree(USB_LDO, template)
    monkeypatch.setattr(scaffold_module, "_find_template_dir", lambda _: template)
    with pytest.raises(ValueError, match="模板目录.*不得重叠"):
        generate_scaffold(out_dir=templates / relative_output, template="usb_ldo", force_overwrite=True)


def test_scaffold_rejects_overwriting_its_wish_workspace(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    wish = run_wish(PROMPT, workspace)
    with pytest.raises(ValueError, match="非空且非 scaffold 产物目录"):
        generate_scaffold(out_dir=workspace, run_cli_validate=False)
    with pytest.raises(ValueError, match="不得覆盖 design_spec.json"):
        generate_scaffold(spec_path=wish.spec_path, out_dir=workspace, force_overwrite=True, run_cli_validate=False)
    assert Path(wish.spec_path).is_file()
    assert Path(wish.journey_path).is_file()


def test_scaffold_does_not_trim_carrier_copper_pours(tmp_path: Path) -> None:
    result = generate_scaffold(
        out_dir=tmp_path / "scaffold", template="esp32_carrier", width_mm=10, height_mm=12,
        holes="none", run_cli_validate=False,
    )
    snap = parse_eprj3_project(result.project_dir)
    polygons = [region.outer for pour in snap.pours for region in pour.fill_regions]
    assert polygons
    assert all(point_in_polygon(point, snap.board_outline_mm) for polygon in polygons for point in polygon)


def test_bom_pack_uses_case03_quantities_dimensions_and_copper_stack(tmp_path: Path) -> None:
    result = generate_bom_pack(S31, tmp_path / "bom", boards=1, spare_mode="beginner")
    csv_path = Path(result.csv_path)
    assert csv_path.name == "lcsc_bom.csv"
    assert csv_path.read_bytes().startswith(codecs.BOM_UTF8)
    with csv_path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        rows = list(reader)
    assert reader.fieldnames == [
        "序号", "立创编号(Supplier Part)", "原厂型号/器件(Manufacturer Part)", "规格参数(Value)",
        "封装(Footprint)", "单板用量", "备件余量", "建议采购总数", "位号(Designator)", "焊接友好度", "采购/焊接提示",
    ]
    assert rows and len(rows) == result.unique_bom_lines
    assert all(None not in row and all(value is not None for value in row.values()) for row in rows)
    assert all(int(row["建议采购总数"]) == int(row["单板用量"]) + int(row["备件余量"]) >= int(row["单板用量"]) for row in rows)
    assert any(int(row["备件余量"]) > 0 for row in rows)
    shopping = Path(result.out_dir, "shopping_list.md").read_text(encoding="utf-8")
    assert "lcsc_bom.csv" in shopping and "beginner" in shopping
    card = Path(result.out_dir, "pcb_order_card.md").read_text(encoding="utf-8")
    assert "48.00 mm x 75.00 mm" in card
    # The committed PCB has both inner layers disabled, despite the case directory name.
    assert "2 层板" in card
    manifest = read_json(Path(result.out_dir, "bom_pack_manifest.json"))
    assert manifest == result.to_dict()
    assert manifest["total_active_components"] == sum(int(row["单板用量"]) for row in rows)
    assert manifest["pcb_order"]["copper_layers"] == 2


@pytest.mark.parametrize("layers", [4, 6])
def test_bom_pack_counts_all_enabled_copper_layers(tmp_path: Path, layers: int) -> None:
    project = tmp_path / "project"
    shutil.copytree(S31, project)
    pcb = Path(parse_eprj3_project(project).pcb_file)
    raw = pcb.read_bytes()
    for index in range(1, layers - 1):
        raw, count = re.subn(rb'("layerName":"Inner%d","use":)false' % index, rb'\g<1>true', raw)
        assert count > 0
    pcb.write_bytes(raw)
    result = generate_bom_pack(project, tmp_path / "bom")
    assert result.pcb_order is not None and result.pcb_order.copper_layers == layers
    assert f"{layers} 层板" in Path(result.pcb_order_card_path).read_text(encoding="utf-8")


@pytest.mark.parametrize("generator", [generate_bom_pack, generate_enclosure])
def test_generators_reject_output_inside_original_project(tmp_path: Path, generator) -> None:
    project = tmp_path / "source"
    shutil.copytree(S31, project)
    output = project / "m6_artifacts"
    with pytest.raises(ValueError, match="原工程目录.*不得重叠"):
        generator(project, output, force_overwrite=True)
    assert not output.exists()


@pytest.mark.parametrize("generator", [generate_bom_pack, generate_enclosure, generate_handoff])
def test_generators_reject_journey_inside_original_project(tmp_path: Path, generator) -> None:
    project = tmp_path / "source"
    shutil.copytree(S31, project)
    wish = run_wish(PROMPT, tmp_path / "wish")
    journey = project / "project_journey.json"
    shutil.copyfile(wish.journey_path, journey)
    original = journey.read_bytes()
    output = tmp_path / "output"
    with pytest.raises(ValueError, match="project_journey.json.*原工程目录"):
        generator(project, output, journey_path=journey)
    assert journey.read_bytes() == original
    assert not output.exists()


@pytest.mark.parametrize(
    "command, filename",
    [("wish", "design_spec.json"), ("bom-pack", "lcsc_bom.csv"), ("enclosure", "enclosure.scad"),
     ("handoff", "board_pins.h")],
)
def test_generators_reject_output_file_linked_to_other_data(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], command: str, filename: str,
) -> None:
    original = tmp_path / "protected"
    original.write_bytes(b"original data")
    output = tmp_path / "output"
    output.mkdir()
    os.link(original, output / filename)
    args = [command, "--out-dir", str(output)]
    if command == "wish":
        args.extend(["--prompt", PROMPT])
    else:
        args.append(str(S31))
    if command != "handoff":
        args.append("--force-overwrite")
    assert cli_main(args) == 3
    assert "链接" in json.loads(capsys.readouterr().out)["error"]
    assert original.read_bytes() == b"original data"


@pytest.mark.parametrize("wall", [float("nan"), float("inf"), 0.0])
def test_enclosure_rejects_invalid_wall_dimensions(tmp_path: Path, wall: float) -> None:
    out_dir = tmp_path / "enclosure"
    with pytest.raises(ValueError, match="外壳.*有限"):
        generate_enclosure(S31, out_dir, wall_mm=wall)
    assert not out_dir.exists()


def test_enclosure_preserves_rounded_outline_and_case03_openings(tmp_path: Path) -> None:
    result = generate_enclosure(S31, tmp_path / "enclosure")
    scad = Path(result.out_dir, "enclosure.scad").read_text(encoding="utf-8")
    outline_match = re.search(r"^pcb_outline = (\[.*\]);$", scad, re.MULTILINE)
    assert outline_match is not None
    outline = json.loads(outline_match[1])
    source_outline = parse_eprj3_project(S31).board_outline_mm
    assert source_outline[0] == source_outline[-1]
    assert len(outline) == result.outline_vertex_count == len(source_outline) - 1 > 30
    for generated, source in zip(outline, source_outline):
        assert generated == pytest.approx(source, abs=0.001)
    switches = {cut.designator: cut.edge for cut in result.side_cutouts if cut.designator.startswith("SW")}
    assert switches == {"SW2": "LEFT", "SW3": "RIGHT", "SW4": "RIGHT"}
    for designator in switches:
        assert re.search(rf"// {designator}: [^\n]+\n\s*translate\(.+\) cube\(.+\);", scad)
    ports = [hole for hole in result.holes if hole.kind == "ACOUSTIC_PORT"]
    assert len(ports) == 1 and ports[0].related_component == "U_MIC" and ports[0].diameter_mm == 3.0
    assert any(cut.kind == "SWITCH_SLOT" and cut.designator == "SW1" for cut in result.top_cutouts)
    assert re.search(r"if \(enable_acoustic_ports\)\s+translate\(.+\) cylinder\(d = 3\.40, .+\);", scad)
    assert re.search(r"if \(enable_top_switch_cutouts\)\s+translate\(.+\) cube\(.+\);", scad)

    code = re.sub(r'//[^\n]*|"[^"\n]*"', "", scad)
    stack = []
    closing = {"}": "{", ")": "(", "]": "["}
    for token in re.findall(r"[{}()\[\]]", code):
        if token in closing:
            assert stack and stack.pop() == closing[token], f"Unexpected closing delimiter {token}"
        else:
            stack.append(token)
    assert not stack
    assert not re.search(r"\b(?:nan|inf|None|True|False)\b|\$\{", code)


@pytest.mark.parametrize(
    "template, include_kit, selftest_name",
    [("esp-idf", True, "bringup_selftest.c"), ("arduino", True, "bringup_selftest.ino"), ("arduino", False, None)],
)
def test_handoff_bringup_kit(tmp_path: Path, template: str, include_kit: bool, selftest_name: str | None) -> None:
    result = generate_handoff(S31, tmp_path, template=template, include_bringup_kit=include_kit)
    assert (tmp_path / "board_pins.h").is_file()
    assert (tmp_path / "soldering_checklist.md").is_file()
    if selftest_name is None:
        assert not list(tmp_path.glob("bringup_selftest.*"))
        assert not (tmp_path / "troubleshooting_guide.md").exists()
        assert not result.selftest_path and not result.troubleshooting_path
        return

    selftest = (tmp_path / selftest_name).read_text(encoding="utf-8")
    assert '#include "board_pins.h"' in selftest
    assert re.search(r"\b3\.0000f\b", selftest)
    if template == "esp-idf":
        assert "BOARD_PIN_VBAT_ADC_SCALE = 3.0000f" in selftest
    else:
        assert "void setup()" in selftest and "void loop()" in selftest
    guide = (tmp_path / "troubleshooting_guide.md").read_text(encoding="utf-8")
    assert "VBAT_SW" in guide and "3.0000x" in guide


@pytest.mark.parametrize("template", ["esp-idf", "arduino", "stm32-hal"])
def test_handoff_escapes_project_name_in_selftest(tmp_path: Path, template: str) -> None:
    project = tmp_path / "source"
    shutil.copytree(S31, project)
    metadata_path = next(project.glob("*.eprj3"))
    metadata = json.loads(metadata_path.read_text(encoding="utf-8-sig"))
    metadata["name"] = 'Bench "A" 100% \\ rev2'
    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
    result = generate_handoff(project, tmp_path / "handoff", template=template)
    selftest = Path(result.selftest_path).read_text(encoding="utf-8")
    escaped = r'Bench \"A\" 100% \\ rev2'
    if template == "arduino":
        assert f'Serial.println("=== {escaped} ' in selftest
    else:
        assert re.search(r'printf\("(?:\\n)?=== %s [^"\n]+", "' + re.escape(escaped) + r'"\);', selftest)


def test_cli_wish_to_hardware_updates_journey(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    workspace = tmp_path / "workspace"
    journey = workspace / "project_journey.json"
    scaffold = workspace / "stage_s3"
    project = scaffold / "project"
    commands = [
        (["wish", "--prompt", "USB 和锂电池供电的 Wi-Fi 语音按键板，56x82mm，M2 孔，预算 95 元",
          "--out-dir", str(workspace)], {"S0", "S1", "S2"}),
        (["scaffold", "--spec", str(workspace / "design_spec.json"), "--out-dir", str(scaffold)], {"S3"}),
        (["validate", str(project)], set()),
        (["check", str(project)], set()),
        (["bom-pack", str(project), "--out-dir", str(workspace / "stage_s5")], {"S5"}),
        (["enclosure", str(project), "--out-dir", str(workspace / "stage_s6")], {"S6"}),
        (["handoff", str(project), "--out-dir", str(workspace / "handoff")], {"S7", "S8"}),
    ]
    completed = set()
    for args, new_stages in commands:
        status = cli_main(args)
        result = json.loads(capsys.readouterr().out)
        assert status == 0, (args[0], result.get("error") or result.get("verdict"))
        if args[0] == "validate":
            assert result["files_checked"] > 0 and all(report["errors"] == 0 for report in result["reports"])
        if args[0] == "scaffold":
            assert result["validation_passed"] and result["validation_errors"] == 0
        completed.update(new_stages)
        stages = read_json(journey)["stages"]
        assert {stage["stage_id"] for stage in stages if stage["status"] == "completed"} == completed
        for stage in stages:
            if stage["stage_id"] in completed:
                assert stage["artifacts"] and all(Path(artifact).exists() for artifact in stage["artifacts"])
                assert stage["updated_at"]
    final_artifacts = {stage["stage_id"]: {Path(path).name for path in stage["artifacts"]} for stage in stages}
    assert {"board_pins.h", "bringup_selftest.c"} <= final_artifacts["S7"]
    assert {"soldering_checklist.md", "troubleshooting_guide.md"} <= final_artifacts["S8"]
