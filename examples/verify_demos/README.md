# Fermix Flagship Formal Verification Demos (`fmx-lean-v1`)

## 简体中文

本目录包含 3 个开箱即用的系统级形式化验证旗舰示例（零外部依赖、零 `sorry`、直接由同一份 Fermix IR 导出至 Lean 4.36.0 与 C23）：

| 示例文件 | 验证主题 | Lean 4.36.0 证明策略 |
| :--- | :--- | :--- |
| `ring_buffer.fmx` | 无锁 2 的幂次环形缓冲：64 位模加/模减游标回绕、剩余槽位守恒、有界批量排空循环不变式与切片 `.len` 边界 | `BitVec 64` + `bv_decide`、`Int` + `omega` |
| `page_table.fmx` | `x86_64` 64 位页表描述符（PTE）位域解码与无分支 W^X（写/执行互斥）安全不变式 | `BitVec 64` + `bv_decide` |
| `uleb128.fmx` | ULEB128 变长整数解码器：7 位载荷/续传位提取、步数上界与切片 `.len` 有界循环不变式 | `BitVec 64` + `bv_decide`、`Int` + `omega` |

### 一条命令导出并在 Lean 4.36.0 中验证

先从种子 C 文件编译 `fermix1`（无需 Rust 工具链）：

```bash
cc -std=c23 -O2 -Icrates/fermix-std/runtime \
  bootstrap/seed/fermix1.c crates/fermix-std/runtime/fermix_std.c \
  -o /tmp/fermix1
```

任选一个旗舰示例，一条命令导出 `.lean` 证明义务：

```bash
/tmp/fermix1 emit-lean examples/verify_demos/page_table.fmx /tmp/page_table.lean
```

- **本地 Lean 4.36.0 零依赖校验**（零报错、零告警、零 `sorryAx`）：
  ```bash
  lean -D warningAsError=true /tmp/page_table.lean
  ```
- **浏览器版 Lean 4 验证**：直接将生成的 `/tmp/page_table.lean` 全文粘贴到 [Lean 4 Web (live.lean-lang.org)](https://live.lean-lang.org/)（仅依赖 Lean 4 标准库 `Std.Tactic.BVDecide`，无需 Mathlib 或任何第三方包）。

### 运行完整三轨交叉验证（Triple-Check）

```bash
python3 scripts/verify-lean-triple-check.py --require-lean
```

该脚本对全部 3 个旗舰示例与黄金夹具（`test_verify_triple_check.fmx`、`test_lean_code_extraction.fmx`）依次执行：
1. **轨道 A（Lean 4.36.0 纯内核）**：`lean -D warningAsError=true` 零告警通过，并校验 `#print axioms` 零 `sorryAx`、零自定义公理污染；
2. **轨道 B（C23 `--profile=audit` 运行期契约插桩）**：合法输入零 trap，非法输入必触发 `FMX_TRAP_AUDIT`（退出码 `4`）；
3. **轨道 C（C vs Lean 差分对拍）**：对导出的 Lean `def`（`#eval`）与编译后的 C23 函数执行边界值与随机输入交叉比对。

## English

This directory contains 3 self-contained, systems-level formal verification demos generated from the same Fermix IR (`fmx-lean-v1`) with zero external dependencies and zero `sorry`:

| Demo File | Verification Scope | Lean 4.36.0 Proof Engine |
| :--- | :--- | :--- |
| `ring_buffer.fmx` | Lock-free power-of-two ring buffer: 64-bit wrapping cursor wrap-around, free-slot conservation, bounded batch drain loop invariant, and slice `.len` bounds | `BitVec 64` + `bv_decide`, `Int` + `omega` |
| `page_table.fmx` | `x86_64` 64-bit Page Table Entry (PTE) bitfield decoding and branchless W^X (Write XOR Execute) security invariant | `BitVec 64` + `bv_decide` |
| `uleb128.fmx` | ULEB128 varint decoder: 7-bit payload/continuation extraction, step-cap bounds, and slice `.len` bounded loop invariant | `BitVec 64` + `bv_decide`, `Int` + `omega` |

### One-Command Export & Lean 4.36.0 Verification

Build `fermix1` directly from the Stage-1 seed C source (no Rust required):

```bash
cc -std=c23 -O2 -Icrates/fermix-std/runtime \
  bootstrap/seed/fermix1.c crates/fermix-std/runtime/fermix_std.c \
  -o /tmp/fermix1
```

Export any flagship demo to a standalone Lean 4 file with one command:

```bash
/tmp/fermix1 emit-lean examples/verify_demos/page_table.fmx /tmp/page_table.lean
```

- **Local Lean 4.36.0 pure-kernel check** (zero errors, zero warnings, zero `sorryAx`):
  ```bash
  lean -D warningAsError=true /tmp/page_table.lean
  ```
- **Browser-based Lean 4 verification**: paste the generated `/tmp/page_table.lean` directly into [Lean 4 Web (live.lean-lang.org)](https://live.lean-lang.org/) (uses only Lean 4 stdlib `Std.Tactic.BVDecide`, no Mathlib or external packages required).

### Run the Full Triple-Check Suite

```bash
python3 scripts/verify-lean-triple-check.py --require-lean
```

This runs all 3 flagship demos plus the golden fixtures (`test_verify_triple_check.fmx`, `test_lean_code_extraction.fmx`) through:
1. **Track A (Real Lean 4.36.0 kernel)**: `lean -D warningAsError=true` with zero warnings, zero `sorryAx`, and audited `#print axioms` output.
2. **Track B (C23 `--profile=audit` runtime contracts)**: zero traps on valid inputs and mandatory `FMX_TRAP_AUDIT` (exit code `4`) traps on invalid inputs.
3. **Track C (C vs Lean differential oracle)**: boundary-value and randomized inputs evaluated against both the compiled C23 functions and the extracted Lean `def`s via `#eval`.
