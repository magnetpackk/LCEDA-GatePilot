# Multi-Vendor Hardware Review Benchmark (`v0_1_3_opencode_go_low`)

- **LCEDA-GatePilot Version**: `0.1.0` (`git:4475f63`)
- **JLCEDA Pro CLI**: `JLCEDA Pro 4.1.126.e878aa07`
- **Blind Mode**: `True` | **Timeout**: `180.0s`
- **Cases Tested (3)**: `case01_typec_ldo_power` (`dffd7e6b0d48...`), `case02_buggy_mcu_benchmark` (`02df0568044d...`), `case03_s31_voice_carrier_4layer` (`5a47e9250795...`)
- **Qualified Vendors (Same Version & Test Suite)**: **1 / 3**

| Vendor ID | Protocol | Model | Cases Passed | Attempts Passed | Avg Latency | Qualified |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: |
| `ocgo_deepseek_v41_flash` | `openai_compat` | `deepseek-v4.1-flash` | 2/3 | 2/3 | 126577 ms | **FAIL** |
| `ocgo_iceman_free` | `openai_compat` | `iceman-contributor-free` | 3/3 | 3/3 | 90057 ms | **PASS** |
| `ocgo_subq_savant_free` | `openai_compat` | `subq-savant-1.4-free` | 2/3 | 2/3 | 94876 ms | **FAIL** |
