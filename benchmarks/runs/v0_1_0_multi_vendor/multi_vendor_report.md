# Multi-Vendor Hardware Review Benchmark (`v0_1_0_multi_vendor`)

- **LCEDA-GatePilot Version**: `0.1.0`
- **JLCEDA Pro CLI**: `JLCEDA Pro 4.1.126.e878aa07`
- **Cases Tested (3)**: `case01_typec_ldo_power`, `case02_buggy_mcu_benchmark`, `case03_s31_voice_carrier_4layer`
- **Qualified Vendors (Same Version & Test Suite)**: **0 / 4**

| Vendor ID | Protocol | Model | Cases Passed | Attempts Passed | Avg Latency | Qualified |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: |
| `codex_sol` | `local_codex` | `gpt-6.2-sol` | 1/3 | 1/3 | 49369 ms | **FAIL** |
| `devin_opus` | `local_devin` | `claude-opus-5-5-high` | 2/3 | 2/3 | 139645 ms | **FAIL** |
| `devin_gemini` | `local_devin` | `gemini-4-neon-high` | 2/3 | 2/3 | 223124 ms | **FAIL** |
| `devin_swe` | `local_devin` | `swe-2-1-high` | 0/3 | 0/3 | 300161 ms | **FAIL** |
