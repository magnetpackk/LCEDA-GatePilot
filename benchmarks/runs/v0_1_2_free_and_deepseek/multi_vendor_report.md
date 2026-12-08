# Multi-Vendor Hardware Review Benchmark (`v0_1_2_free_and_deepseek`)

- **LCEDA-GatePilot Version**: `0.1.0` (`git:4475f63`)
- **JLCEDA Pro CLI**: `JLCEDA Pro 4.1.126.e878aa07`
- **Blind Mode**: `True` | **Timeout**: `360.0s`
- **Cases Tested (3)**: `case01_typec_ldo_power` (`dffd7e6b0d48...`), `case02_buggy_mcu_benchmark` (`02df0568044d...`), `case03_s31_voice_carrier_4layer` (`5a47e9250795...`)
- **Qualified Vendors (Same Version & Test Suite)**: **2 / 7**

| Vendor ID | Protocol | Model | Cases Passed | Attempts Passed | Avg Latency | Qualified |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: |
| `ocgo_deepseek_v41_flash` | `openai_compat` | `deepseek-v4.1-flash` | 0/3 | 0/3 | 117008 ms | **FAIL** |
| `ocgo_iceman_free` | `openai_compat` | `iceman-contributor-free` | 2/3 | 2/3 | 132990 ms | **FAIL** |
| `ocgo_subq_savant_free` | `openai_compat` | `subq-savant-1.4-free` | 0/3 | 0/3 | 78173 ms | **FAIL** |
| `deepseek_v4_chat` | `openai_compat` | `deepseek-chat` | 3/3 | 3/3 | 8740 ms | **PASS** |
| `codex_sol` | `local_codex` | `gpt-6.2-sol` | 3/3 | 3/3 | 60966 ms | **PASS** |
| `devin_swe_flash` | `local_devin` | `swe-2-flash-high` | 2/3 | 2/3 | 182881 ms | **FAIL** |
| `devin_swe` | `local_devin` | `swe-2-1-high` | 0/3 | 0/3 | 360246 ms | **FAIL** |
