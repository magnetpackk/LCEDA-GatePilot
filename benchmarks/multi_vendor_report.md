# Multi-Vendor Hardware Review Benchmark (`v0_1_1_blind`)

- **LCEDA-GatePilot Version**: `0.1.0` (`git:9b2f8c7`)
- **JLCEDA Pro CLI**: `JLCEDA Pro 4.1.126.e878aa07`
- **Blind Mode**: `True` | **Timeout**: `360.0s`
- **Cases Tested (3)**: `case01_typec_ldo_power` (`dffd7e6b0d48...`), `case02_buggy_mcu_benchmark` (`02df0568044d...`), `case03_s31_voice_carrier_4layer` (`5a47e9250795...`)
- **Qualified Vendors (Same Version & Test Suite)**: **2 / 3**

| Vendor ID | Protocol | Model | Cases Passed | Attempts Passed | Avg Latency | Qualified |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: |
| `codex_sol` | `local_codex` | `gpt-6.2-sol` | 2/3 | 2/3 | 61176 ms | **FAIL** |
| `devin_opus` | `local_devin` | `claude-opus-5-5-high` | 3/3 | 3/3 | 137854 ms | **PASS** |
| `devin_gemini` | `local_devin` | `gemini-4-neon-high` | 3/3 | 3/3 | 242494 ms | **PASS** |
