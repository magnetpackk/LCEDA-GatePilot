// =============================================================================
// Muse S31 Asuka ZeroCarrier - LCEDA-GatePilot 参数化机电协同 3D 外壳
// 工程指纹 SHA-256: 2965ec6a1240a9194f4016d820ae4f70820d4e420fbccebf747976d6b78de325
// 实测 PCB 板框: 48.00 mm x 75.00 mm (36 个边界顶点)
// =============================================================================

$fn = 36;

// --- 可自定义参数区（直接修改即可适配不同 3D 打印机与装配需求）---
part = "both"; // 可选: "both"(装配视图) | "print_layout"(底壳+上盖平铺打印) | "bottom" | "top" | "pcb_preview"
wall = 2.00;                // 外壳壁厚 (mm)
clearance = 0.25;          // PCB 与壳体内壁单边装配公差 (mm，PLA/光敏树脂建议 0.20~0.30)
pcb_t = 1.60;              // PCB 板厚 (mm，默认 1.6mm)
bottom_cavity = 5.00;     // PCB 底面下方净空高度 (mm，给底层焊脚/器件留空)
top_cavity = 10.00;       // PCB 顶面上方净空高度 (mm)
base_floor = 1.80;         // 底壳底板厚度 (mm)
lid_roof = 1.80;           // 上盖顶板厚度 (mm)
lip_height = 2.00;         // 上下盖止口嵌合高度 (mm)
ledge_inset = 1.20;        // PCB 内撑台阶宽度 (mm)
enable_side_cutouts = true;
enable_top_switch_cutouts = true;
enable_acoustic_ports = true;

pcb_w = 48.000;
pcb_h = 75.000;
pcb_outline = [[46.000, 0.000], [1.000, 0.000], [0.805, 0.019], [0.617, 0.076], [0.444, 0.169], [0.293, 0.293], [0.169, 0.444], [0.076, 0.617], [0.019, 0.805], [0.000, 1.000], [0.000, 73.000], [0.038, 73.390], [0.152, 73.765], [0.337, 74.111], [0.586, 74.414], [0.889, 74.663], [1.235, 74.848], [1.610, 74.962], [2.000, 75.000], [46.000, 75.000], [46.390, 74.962], [46.765, 74.848], [47.111, 74.663], [47.414, 74.414], [47.663, 74.111], [47.848, 73.765], [47.962, 73.390], [48.000, 73.000], [48.000, 2.000], [47.962, 1.610], [47.848, 1.235], [47.663, 0.889], [47.414, 0.586], [47.111, 0.337], [46.765, 0.152], [46.390, 0.038]];

pcb_z0 = base_floor + bottom_cavity;
pcb_z1 = pcb_z0 + pcb_t;
shell_h_bottom = pcb_z1 + 1.0;
shell_total_h = pcb_z1 + top_cavity + lid_roof;

module pcb_2d() {
    polygon(points = pcb_outline);
}

module outer_2d(extra = 0) {
    offset(r = clearance + wall + extra) pcb_2d();
}

module inner_2d(extra = 0) {
    offset(r = clearance + extra) pcb_2d();
}

module pcb_preview_solid() {
    color("#1b7f4b", 0.85)
    translate([0, 0, pcb_z0])
    linear_extrude(height = pcb_t)
    pcb_2d();
}

module side_cutout_volumes() {
    if (enable_side_cutouts) {
        // SW2: 侧按轻触按键操作窗口 (LEFT)
        translate([-clearance - wall - 1.5, 17.200, pcb_z1 + (0.00)]) cube([6.25, 7.60, 4.40]);
        // SW3: 侧按轻触按键操作窗口 (RIGHT)
        translate([pcb_w - 2.0, 18.200, pcb_z1 + (0.00)]) cube([6.25, 7.60, 4.40]);
        // SW4: 侧按轻触按键操作窗口 (RIGHT)
        translate([pcb_w - 2.0, 5.200, pcb_z1 + (0.00)]) cube([6.25, 7.60, 4.40]);
    }
}

module bottom_shell() {
    difference() {
        union() {
            // 外壳底壁 + 侧壁
            difference() {
                linear_extrude(height = shell_h_bottom) outer_2d();
                translate([0, 0, base_floor])
                    linear_extrude(height = shell_h_bottom) inner_2d();
            }
            // PCB 四周内撑台阶（托住板边并留出底层焊点空腔）
            translate([0, 0, base_floor])
            difference() {
                linear_extrude(height = bottom_cavity) inner_2d();
                translate([0, 0, -0.1])
                    linear_extrude(height = bottom_cavity + 0.2) offset(delta = -ledge_inset) pcb_2d();
            }
        }
        // 扣除螺丝通孔与侧壁接口开窗
        // 止口内阶
        translate([0, 0, shell_h_bottom - lip_height])
        difference() {
            linear_extrude(height = lip_height + 0.2) outer_2d(0.2);
            translate([0, 0, -0.1]) linear_extrude(height = lip_height + 0.4) offset(r = clearance + wall * 0.5) pcb_2d();
        }
        side_cutout_volumes();
    }
}

module top_lid() {
    lid_h = shell_total_h - (shell_h_bottom - lip_height);
    difference() {
        union() {
            translate([0, 0, shell_h_bottom - lip_height])
            difference() {
                linear_extrude(height = lid_h) outer_2d();
                translate([0, 0, -0.1])
                    linear_extrude(height = lid_h - lid_roof + 0.1) inner_2d();
            }
        }
        // 外阶匹配止口
        translate([0, 0, shell_h_bottom - lip_height - 0.1])
        linear_extrude(height = lip_height + 0.1)
            offset(r = clearance + wall * 0.5 + 0.12) pcb_2d();
        side_cutout_volumes();
        if (enable_acoustic_ports)
            translate([8.499, 41.999, shell_total_h - lid_roof - 1.0]) cylinder(d = 3.40, h = lid_roof + 2.0);
        if (enable_top_switch_cutouts)
            translate([16.600, 43.000, shell_total_h - lid_roof - 1.0]) cube([9.80, 5.00, lid_roof + 2.0]);
    }
}

if (part == "bottom") {
    color("#3b82f6", 0.92) bottom_shell();
} else if (part == "top") {
    color("#94a3b8", 0.88) top_lid();
} else if (part == "pcb_preview") {
    pcb_preview_solid();
} else if (part == "print_layout") {
    color("#3b82f6", 0.92) bottom_shell();
    translate([pcb_w + 15, 0, shell_total_h])
    rotate([180, 0, 0])
    color("#94a3b8", 0.88) top_lid();
} else {
    color("#3b82f6", 0.92) bottom_shell();
    translate([0, 0, 0]) color("#94a3b8", 0.55) top_lid();
    pcb_preview_solid();
}
