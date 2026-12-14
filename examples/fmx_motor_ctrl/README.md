# `fmx_motor_ctrl` — Embedded Industrial Vertical Slice (`#43 P4.1`)

## 简体中文

本目录提供 Fermix「可形式化验证的嵌入式 / 底层算子」路线图（`#43`）的 **Phase 4 端到端垂直切片**，在零外部依赖、零 `libc`、零 `sorry` 证明义务的前提下，演示工业电机控制器的完整三轨编译与验收闭环：

- **`motor_ctrl.fmx`**：
  - **4 字节 UART 帧解析**：`[0xAA, speed_hi, speed_lo, xor_crc]`，使用只读切片 `[u8]`、定长栈数组 `[u8; 4]` 与窄整型（`u8`/`u16`/`i16`/`u32`）；
  - **紧凑状态机与穷尽匹配**：单元 `enum MotorState`（`Idle` / `Running` / `FaultOvertemp`）与穷尽 `match`；
  - **85°C 过温切断与 70°C 迟滞恢复锁存**：温度 $\ge 85^\circ\text{C}$ 立即进入 `FaultOvertemp` 并强制 `pwm_duty = 0`；温度仍高于 $70^\circ\text{C}$（如 $75^\circ\text{C}$）时保持锁存；降至 $\le 70^\circ\text{C}$ 后恢复至 `Idle`；
  - **饱和算术限幅与斜坡控制**：全程使用 `@sat_clamp` / `@sat_add` / `@sat_sub`（零有符号溢出 UB）；
  - **确定性静态预算与形式化契约**：`@no_recursion`、有界循环 `loop(max = 4)` / `loop(max = 16)`、`@bitfield(u8)` 遥测寄存器打包，以及可导出至 Lean 4（`fmx-lean-v1`）的 `where requires` / `ensures` 契约。
- **`host_sim.c`**：C99/C23 主机端仿真测试套件，覆盖正常斜坡控制、PWM 饱和限幅、坏 CRC/同步头丢帧、85°C 切断、75°C 迟滞锁存、70°C 恢复、批量帧流处理，以及自定义 `FMX_TRAP(code)` 裸机陷阱钩子。
- **`verify_motor_ctrl.py`**：一键验收脚本，串联 `check`、`--profile=freestanding --c-std=c99` 编译体积测量、`--profile=verify` Lean 4 零 `sorry` 核验与 ASan+UBSan 主机仿真。

## Overview

End-to-end embedded industrial vertical slice for Fermix roadmap `#43` (`P4.1`), combining:

- **4-byte UART command frame parser** (`[0xAA, speed_hi, speed_lo, xor_crc]`) over `[u8]` slices, `[u8; 4]` stack arrays, and narrow fixed-width integers (`u8`, `u16`, `i16`, `u32`);
- **Compact unit-`enum` FSM** (`Idle`, `Running`, `FaultOvertemp`) with exhaustive `match`;
- **Thermal protection with hysteresis**: 85°C hard cutoff (`pwm_duty = 0`), latched above 70°C (e.g. 75°C), recovering to `Idle` at $\le$ 70°C;
- **Saturating PWM clamping & ramping** via `@sat_clamp` / `@sat_add` / `@sat_sub` (zero signed-overflow UB);
- **Static determinism & formal verification**: `@no_recursion`, bounded `loop(max = 4)` / `loop(max = 16)`, `@bitfield(u8)` telemetry packing, and `where requires` / `ensures` contracts exported to Lean 4 (`fmx-lean-v1`).

## Quick Start

```bash
# One-command full verification (bootstraps Stage-1 fermix1 from seed automatically)
python3 examples/fmx_motor_ctrl/verify_motor_ctrl.py

# Or pass an existing fermix1 / fermix binary and C compiler
python3 examples/fmx_motor_ctrl/verify_motor_ctrl.py --compiler ./fermix1 --cc gcc
```

Manual commands:

```bash
# 1. Type & safety check
fermix1 check examples/fmx_motor_ctrl/motor_ctrl.fmx

# 2. Freestanding C99 emission + zero-libc object compilation
fermix1 emit --lib --profile=freestanding --c-std=c99 \
  examples/fmx_motor_ctrl/motor_ctrl.fmx /tmp/motor_ctrl
gcc -std=c99 -pedantic -ffreestanding -fno-builtin -O2 -Wall -Wextra -Werror \
  -c /tmp/motor_ctrl.c -o /tmp/motor_ctrl.o
size /tmp/motor_ctrl.o

# 3. Lean 4 proof obligation export (--profile=verify)
fermix1 emit --profile=verify \
  examples/fmx_motor_ctrl/motor_ctrl.fmx /tmp/motor_ctrl.lean
lean -D warningAsError=true /tmp/motor_ctrl.lean

# 4. Host simulation under ASan + UBSan (C99 & C23)
gcc -std=c99 -pedantic -O2 -Wall -Wextra -Werror -fsanitize=address,undefined \
  -I/tmp examples/fmx_motor_ctrl/host_sim.c -o /tmp/host_sim
/tmp/host_sim
```

## Measured Metrics (x86_64 Linux, GCC 15.2.0 `-O2`)

| Gate | Result |
| --- | --- |
| Freestanding C99 object (`-ffreestanding -fno-builtin -O2`) | `.text = 2286 B`, `.data = 0 B`, `.bss = 0 B`, 0 libc headers (`<stdio.h>`/`<stdlib.h>`/`<string.h>`) |
| `sizeof(MotorCtrl)` / `sizeof(MotorState)` | `24 B` / `4 B` |
| Lean 4 `--profile=verify` (`fmx-lean-v1`) | `9` obligations proved by `lean -D warningAsError=true`, `0 sorry`, `0 sorryAx` |
| Host simulation (`host_sim.c`) | PASS under both C99 (`-pedantic`) and C23 with `-fsanitize=address,undefined` |
