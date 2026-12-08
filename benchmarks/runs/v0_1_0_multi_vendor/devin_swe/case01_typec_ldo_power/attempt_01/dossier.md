# Hardware Review Dossier: Case01_LDO_Power_Clean
- PCB BBox (mm): (0.0, 0.0, 48.00000051999999, 74.99999986)
- Components PCB/SCH: 13 / 13
- Vias: 0, Tracks: 297, Holes(NPTH): 0, Regions: 0
- Active Layers: [(1, 'TOP', 'Top Layer'), (2, 'BOTTOM', 'Bottom Layer'), (3, 'TOP_SILK', 'Top Silkscreen Layer'), (4, 'BOT_SILK', 'Bottom Silkscreen Layer'), (5, 'TOP_SOLDER_MASK', 'Top Solder Mask Layer'), (6, 'BOT_SOLDER_MASK', 'Bottom Solder Mask Layer'), (7, 'TOP_PASTE_MASK', 'Top Paste Mask Layer'), (8, 'BOT_PASTE_MASK', 'Bottom Paste Mask Layer'), (9, 'TOP_ASSEMBLY', 'Top Assembly Layer'), (10, 'BOT_ASSEMBLY', 'Bottom Assembly Layer'), (11, 'OUTLINE', 'Board Outline Layer'), (12, 'MULTI', 'Multi-Layer'), (13, 'DOCUMENT', 'Document Layer'), (14, 'MECHANICAL', 'Mechanical Layer'), (47, 'HOLE', 'Hole Layer'), (48, 'COMPONENT_SHAPE', 'Component Shape Layer'), (49, 'COMPONENT_MARKING', 'Component Marking Layer'), (50, 'PIN_SOLDERING', 'Pin Soldering Layer'), (51, 'PIN_FLOATING', 'Pin Floating Layer'), (53, '3D_SHELL_OUTLINE', '3D Shell Outline Layer'), (54, '3D_SHELL_TOP', '3D Top Layer'), (55, '3D_SHELL_BOTTOM', '3D Bottom Layer'), (56, 'DRILL_DRAWING', 'Drill Drawing Layer'), (57, 'OTHER', 'Ratline Layer')]

## Components Summary
- `C1` (TOP, (17.00,5.00)mm, ang=0.0°): mfg=`47uF`, lcsc=`C96123`, fp=`C1206`, dnp=False
- `C2` (TOP, (17.00,8.50)mm, ang=0.0°): mfg=`47uF`, lcsc=`C96123`, fp=`C1206`, dnp=False
- `C3` (TOP, (31.50,2.00)mm, ang=0.0°): mfg=`10uF`, lcsc=`C14860`, fp=`C1206`, dnp=False
- `C4` (TOP, (30.00,8.20)mm, ang=180.0°): mfg=`10uF`, lcsc=`C14860`, fp=`C1206`, dnp=False
- `D1` (TOP, (24.50,5.00)mm, ang=0.0°): mfg=`PMEG3050BEP,115`, lcsc=`C456148`, fp=`SOD-128_L3.7-W2.5-LS4.7-RD`, dnp=False
- `J_BAT` (TOP, (6.20,14.00)mm, ang=0.0°): mfg=`LiPo BAT_2P`, lcsc=`C36717`, fp=`HDR-TH_2P-P2.54-V-M`, dnp=False
- `Q1` (TOP, (24.50,9.50)mm, ang=0.0°): mfg=`AO3401`, lcsc=`C20634975`, fp=`SOT-23-3_L2.9-W1.6-P1.90-LS2.8-BR`, dnp=False
- `R1` (TOP, (24.50,13.50)mm, ang=0.0°): mfg=`100k`, lcsc=`C149504`, fp=`R0805`, dnp=False
- `R2` (TOP, (24.50,16.00)mm, ang=0.0°): mfg=`0805W8F1003T5E`, lcsc=`C149504`, fp=`R0805`, dnp=False
- `R3` (TOP, (31.50,10.00)mm, ang=0.0°): mfg=`10k`, lcsc=`C38522`, fp=`R0805`, dnp=False
- `R4` (TOP, (31.50,13.00)mm, ang=0.0°): mfg=`100k`, lcsc=`C149504`, fp=`R0805`, dnp=False
- `SW1` (TOP, (21.50,45.50)mm, ang=0.0°): mfg=`SS-12D00-G3`, lcsc=`C22355741`, fp=`SW-TH_3P-L8.8-W3.9-P2.50_SS12D00G3`, dnp=False
- `U2` (TOP, (31.50,5.50)mm, ang=0.0°): mfg=`ME6211C30M5G-N`, lcsc=`C403651`, fp=`SOT-23-5_L2.9-W1.6-P0.95-LS2.8-BL`, dnp=False

## Nets & Pin Connections
- `ESP_3V3`: R3.1
- `GND`: C1.2, C2.2, C3.2, C4.2, J_BAT.2, R2.2, R4.2, SW1.1, U2.2
- `LDO_EN`: R3.2, R4.1, U2.3
- `PWR_GATE`: Q1.1, R1.1, SW1.2
- `VBAT`: J_BAT.1, Q1.2, R1.2
- `VBAT_SW`: D1.2, Q1.3, R2.1
- `VSYS`: C1.1, C2.1, C3.1, D1.1, U2.1
- `V_PERIPH`: C4.1, U2.5

## Deterministic DFM Gate Summary (verdict=CONDITIONAL_PASS)
- G1_SILK_OVER_PAD: CONDITIONAL_PASS (B=0, W=11, Inc=0, min_mm=0.0)
- G2_VIA_TO_MASK: PASS (B=0, W=0, Inc=0, min_mm=None)
- G3_RF_KEEPOUT: PASS (B=0, W=0, Inc=0, min_mm=None)
- G4_NPTH_CLEARANCE: PASS (B=0, W=0, Inc=0, min_mm=None)
- G5_BOM_LCSC: PASS (B=0, W=0, Inc=0, min_mm=None)
  - [CONDITIONAL_PASS] G1_SILK_OVER_PAD `C2.1`: 丝印 (board_attr_designator: 'C1') 与 C2.1 阻焊开窗重叠
  - [CONDITIONAL_PASS] G1_SILK_OVER_PAD `U2.5`: 丝印 (footprint_silk: '6faf49d06bb86f71:e12') 与 U2.5 阻焊开窗重叠（封装内固有图元，建议修库）
  - [CONDITIONAL_PASS] G1_SILK_OVER_PAD `R3.2`: 丝印 (footprint_silk: '6faf49d06bb86f71:e13') 与 R3.2 阻焊开窗重叠（封装内固有图元，建议修库）
  - [CONDITIONAL_PASS] G1_SILK_OVER_PAD `R3.2`: 丝印 (footprint_silk: '6faf49d06bb86f71:e17') 与 R3.2 阻焊开窗重叠（封装内固有图元，建议修库）
  - [CONDITIONAL_PASS] G1_SILK_OVER_PAD `U2.4`: 丝印 (footprint_silk: '6faf49d06bb86f71:e18') 与 U2.4 阻焊开窗重叠（封装内固有图元，建议修库）
  - [CONDITIONAL_PASS] G1_SILK_OVER_PAD `D1.1`: 丝印 (footprint_silk: 'f8bd15de61657764:e10') 与 D1.1 阻焊开窗重叠（封装内固有图元，建议修库）
  - [CONDITIONAL_PASS] G1_SILK_OVER_PAD `Q1.3`: 丝印 (board_attr_designator: 'D1') 与 Q1.3 阻焊开窗重叠
  - [CONDITIONAL_PASS] G1_SILK_OVER_PAD `R1.1`: 丝印 (board_attr_designator: 'Q1') 与 R1.1 阻焊开窗重叠
  - [CONDITIONAL_PASS] G1_SILK_OVER_PAD `C4.1`: 丝印 (footprint_silk: '05ae467845413e8e:e8') 与 C4.1 阻焊开窗重叠（封装内固有图元，建议修库）
  - [CONDITIONAL_PASS] G1_SILK_OVER_PAD `C4.1`: 丝印 (footprint_silk: '05ae467845413e8e:e9') 与 C4.1 阻焊开窗重叠（封装内固有图元，建议修库）
  - [CONDITIONAL_PASS] G1_SILK_OVER_PAD `R4.1`: 丝印 (board_attr_designator: 'R3') 与 R4.1 阻焊开窗重叠