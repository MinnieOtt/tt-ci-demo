# CI report — last 14d (generated 2026-11-27T20:00Z)

## Health

| metric | value |
|---|---|
| main status | 🔴 RED since 2026-11-25T12:37 |
| main success rate | 57.4% over 61 runs |
| time to green (median / max) | 7.77h / 21.78h |
| queue p50 / p90 | 195.8s / 1790.8s |
| job duration p50 / p90 | 273.6s / 843.1s |
| queue p90 by hw | cpu: 37.6s, llmbox: 2213.9s, n150: 205.1s, n300: 374.2s, p150: 552.3s |

## Regressions on main

| test | hw | red for | bisect window | owners |
|---|---|---|---|---|
| `unit-ops[cpu,py312]::tests.ops.test_ops::test_matmul_pcc` | cpu | 8 runs | `972a67c4..fc074d50` | @your-org/ops-team |

## Top 5 failure clusters

### `cb3e5bf9e2` · infra · 22 runs · 4 tests
- **Pattern:** `RuntimeError: Device timeout on chip N after N`
- **Hardware:** llmbox · **on main:** True · **seen:** 2026-11-14 → 2026-11-27
- **Owners:** @your-org/hw-team
- **Tests:** `hw-multichip[llmbox,py311]::tests.hw.test_device::test_device_opens`, `hw-multichip[llmbox,py311]::tests.hw.test_device::test_multichip_allreduce`, `hw-multichip[llmbox,py312]::tests.hw.test_device::test_device_opens`, `hw-multichip[llmbox,py312]::tests.hw.test_device::test_multichip_allreduce`

### `7486d7ff7f` · infra · 12 runs · 1 tests
- **Pattern:** `AssertionError: eth link training timeout on chip N`
- **Hardware:** n300 · **on main:** True · **seen:** 2026-11-14 → 2026-11-26
- **Owners:** @your-org/hw-team
- **Tests:** `hw-sanity[n300,py312]::tests.hw.test_device::test_eth_link_training`

### `2e773123da` · product · 8 runs · 1 tests
- **Pattern:** `AssertionError: PCC N < N (out tensor at 0x?)`
- **Hardware:** cpu · **on main:** True · **seen:** 2026-11-25 → 2026-11-27
- **Owners:** @your-org/ops-team
- **Tests:** `unit-ops[cpu,py312]::tests.ops.test_ops::test_matmul_pcc`

### `6f68b63fdf` · product · 5 runs · 1 tests
- **Pattern:** `AssertionError: assert (N, N) == (N, N)`
- **Hardware:** cpu · **on main:** False · **seen:** 2026-11-19 → 2026-11-26
- **Owners:** @your-org/core-team
- **Tests:** `unit-core[cpu,py312]::tests.core.test_core::test_tile_layout_pads`

## Flaky tests

| test | fail rate | flips/runs | same-SHA mixed | cause → action | owners |
|---|---|---|---|---|---|
| `hw-sanity[n300,py312]::tests.hw.test_device::test_eth_link_training` | 14.8% | 18/61 | 6 | infra → fix runner / hardware pool | @your-org/hw-team |
| `hw-multichip[llmbox,py311]::tests.hw.test_device::test_multichip_allreduce` | 14.8% | 16/61 | 5 | infra → fix runner / hardware pool | @your-org/hw-team |
| `hw-multichip[llmbox,py311]::tests.hw.test_device::test_device_opens` | 14.8% | 16/61 | 5 | infra → fix runner / hardware pool | @your-org/hw-team |
| `hw-multichip[llmbox,py312]::tests.hw.test_device::test_multichip_allreduce` | 9.8% | 10/61 | 2 | infra → fix runner / hardware pool | @your-org/hw-team |
| `hw-multichip[llmbox,py312]::tests.hw.test_device::test_device_opens` | 9.8% | 10/61 | 2 | infra → fix runner / hardware pool | @your-org/hw-team |
