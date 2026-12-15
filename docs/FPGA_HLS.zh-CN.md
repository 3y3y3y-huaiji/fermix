<h3><a href="FPGA_HLS.md">English</a> | 简体中文</h3>

# FPGA SoC 固件与确定性 C99/C23 HLS 开发指南

Fermix 提供了一套零未定义行为（zero-UB）、无指针别名的系统级前端，同时面向 **FPGA SoC 嵌入式固件**（如 MicroBlaze/VexRiscv 等 RISC-V 软核，以及 Zynq/ZynqMP 上的 ARM 硬核 PS）与 **确定性 C-to-RTL 高层次综合（HLS）** 工具链（AMD Vitis HLS、Bambu）。

得益于局部可变值语义（独占 `inout` 禁止别名重叠）、显式能力约束（`using (Mem)`）、显式有界循环（`loop(max = N)`）以及三态定宽整数算术（`@sat_*`、`@wrap_*`、`@checked_*`），Fermix 生成的 ISO C99/C23 代码天然消除了阻碍 HLS 流水线调度的指针别名歧义与有符号溢出 UB。

参考示例：[`examples/fpga_dsp_axis.fmx`](../examples/fpga_dsp_axis.fmx)。

---

## 1. FPGA SoC 软核 / 硬核固件开发

面向无操作系统、无堆分配的裸机 RISC-V 软核或 Zynq ARM 处理器时，使用 `--lib --profile=freestanding`：

```bash
# 生成独立（freestanding）C23 代码（若使用旧版嵌入式工具链可追加 --c-std=c99）
fermix1 emit --lib --profile=freestanding examples/fpga_dsp_axis.fmx build/fpga_dsp_axis
```

独立固件模式的核心保证：

- **零标准库、零堆内存**：`--profile=freestanding` 输出自包含的 C99/C23 代码，不依赖 `malloc` 或 `libc` 运行时，配合 `@no_recursion` 确保确定性栈空间。
- **位精确 `@packed` 与 `@align(N)` 布局**：`@packed` 生成 `FMX_PACKED`（`__attribute__((packed))`），适用于 DMA 描述符与 AXI-Stream 帧；`@align(N)`（如 `@align(64)`）用于对齐缓存行或 DMA 突发边界。
- **类型化 MMIO 与位域**：硬件控制/状态寄存器通过 `@mmio(addr, RO|WO|RW)`、`@mmio_read` 和 `@mmio_write` 声明并在标注 `using (Mem)` 的函数 `raw(Mem)` 块中访问；位域（`@bitfield(u32)`、`@bits(offset, width)`、`@bf_get`、`@bf_set`）替代易错的手写移位掩码宏。
- **饱和控制算术**：`@sat_add`、`@sat_sub`、`@sat_mul` 和 `@sat_clamp` 对定宽整数执行确定性饱和钳位，避免回绕或有符号溢出 UB。

```fmx
module soc_axi_gpio;

@mmio(0x4000_0000, RO) const AXI_STATUS_REG: u32 = 0;
@mmio(0x4000_0004, RW) const AXI_CTRL_REG: u32 = 0;

@align(64)
@packed
pub frozen struct DmaDesc {
    pub src_addr: u32,
    pub len_bytes: u16,
    pub flags: u16,
}

@no_recursion
export "C" fn kick_dma_if_ready(gain: i16, offset: i16) -> i16 using (Mem) {
    let st: u32 = raw(Mem) { @mmio_read(AXI_STATUS_REG) };
    if (st & 1) == 0 {
        return 0;
    }
    raw(Mem) { @mmio_write(AXI_CTRL_REG, 1); }
    let scaled: i16 = @sat_mul.[i16](gain, 4);
    return @sat_add.[i16](scaled, offset);
}
```

---

## 2. 确定性 C-to-RTL HLS 前端（Vitis HLS / Bambu）

HLS 工具依赖可预测的静态循环边界、无别名的存储接口以及严格符合标准且无 UB 的 C99/C23 代码。

### C99 / C23 导出与 `FMX_RESTRICT`

使用以下命令生成 Vitis HLS / Bambu 广泛支持的严格 C99（或 C23）代码：

```bash
fermix1 emit --lib --profile=freestanding --c-std=c99 examples/fpga_dsp_axis.fmx build/fpga_dsp_axis_c99
gcc -std=c99 -Wall -Wextra -Werror -c build/fpga_dsp_axis_c99.c -o build/fpga_dsp_axis_c99.o
```

- **切片/引用参数自动附加 `FMX_RESTRICT`**：Fermix 的泡利不相容语义保证 `inout` 参数绝不与其他 `inout` 或只读引用重叠。代码生成器在指针参数上输出 `FMX_RESTRICT`（C99/C23 下展开为 `restrict`），使 HLS 调度器无需繁琐的手写 `#pragma HLS` 即可推断无别名 BRAM/AXI-Master 接口。
- **显式有界循环 `loop(max = N)`**：降级为带静态上限 `N` 的 `CORE_BOUNDED_LOOP`。即便运行时实际抽头数 `taps <= N` 动态变化，HLS 工具仍可据此综合出确定性的 FSM 状态数、展开因子与最坏延迟上界。
- **支配区间守卫 BCE 与 `@copy_slice`**：在切片循环前使用 `if base >= 0 && count > 0 && base + count <= (samples.len as i64)` 进行区间守卫后，编译器可消除 `for i in 0..count` 循环体内的 `fmx_idx_check` 检查，生成干净的 `samples[base + i]` C 循环；`@copy_slice` 则用于将输入窗口批量搬移至片上 BRAM 暂存区。
- **零 UB 三态整数算术**：`@sat_*`、`@wrap_*` 和 `@checked_*` 降级为无有符号溢出 UB 的显式分支/掩码/宽位 C 辅助函数，确保 C 仿真（`csim`）、C/RTL 协同仿真（`cosim`）与综合后 RTL 行为逐位一致。
- **`@packed frozen struct` 位精确 AXI-Stream 帧**：`AxisSample` 将 `raw_adc: i16`、`gain: i16` 与 `valid: bool` 打包为确定性内存布局，适配 AXI-Stream（`hls::stream`）流式传输。
- **纯 F-Core 函数与 `using (Mem)` 副作用隔离**：纯 DSP 算子（如 `dsp_clamp_gain`、`fir_window_mac`）不声明 `using (Mem)`，在静态类型层面保证其不访问全局 MMIO/AXI-Lite 状态，可直接综合为纯组合/流水线数据通路模块。

---

## 3. 综合前形式化验证（`where` + `ghost` + `emit-lean`）

FPGA 综合与布局布线通常耗时数十分钟至数小时。Fermix 支持在综合前**数秒内**完成定点溢出自由度、循环终止性与 FIFO/切片边界的形式化证明：

1. 在算子上标注 `where requires(...)` / `where ensures(...)` 契约以及 `ghost` / `observe` 断言。
2. 运行 `fermix1 emit-lean`，将纯函数定义、有界循环终止变体与契约证明义务导出为零外部依赖的独立 Lean 4 文件（`fmx-lean-v1`）。

```bash
# 1. 静态类型、MVS 独占借用、能力与契约检查
fermix1 check examples/fpga_dsp_axis.fmx

# 2. 宿主机自测试运行
fermix1 run examples/fpga_dsp_axis.fmx

# 3. 导出 Lean 4 证明义务，执行综合前形式化验证
fermix1 emit-lean examples/fpga_dsp_axis.fmx /tmp/fpga_dsp_axis.lean
```

针对 `examples/fpga_dsp_axis.fmx`，`emit-lean` 会自动生成：
- `dsp_clamp_gain` 的输出范围定理（`result >= -2048`、`result <= 2047` 及 `i16` 无溢出范围 `[-32768, 32767]`）。
- `fir_window_mac` 中 `loop(max = 64)` 的终止性证明义务。
- 由 `where requires(...)` 推导出的 `observe` 不变量定理（`taps >= 1 && taps <= 64`）。

---

## 4. 路线图（`fermix-lang/fermix#97`）

Route 1（本文档与 `examples/fpga_dsp_axis.fmx`）提供了当前即可使用的 C99/C23 HLS 与 SoC 固件工作流。[`fermix-lang/fermix#97`](https://github.com/fermix-lang/fermix/issues/97) 中规划的 Route 2 后续演进包括：

- **`fermix1 emit-verilog`**：直接消费 `CoreModule` IR 的 Verilog-2001 / SystemVerilog RTL 后端（`CORE_BOUNDED_LOOP` → FSM/展开流水线、`@sat_*` → DSP48 饱和单元、`@packed frozen struct` → AXI-Stream 总线、纯函数 vs `using (Mem)` → 组合逻辑 vs BRAM 模块）。
- **任意窄位宽整数（`u1..u12`、`i1..i12`）**：按实际位宽精确分配 LUT/DSP 资源，避免对齐到 16/32 位造成面积浪费。
- **`pipeline(II = 1)`**：显式启动间隔（Initiation Interval）指令，直接映射为 HLS pragma 与原生 RTL 流水线级。
- **`@clock` 与 `using (CDC)`**：类型系统级跨时钟域隔离，在编译期拦截异步时钟域交叉导致的亚稳态风险。
