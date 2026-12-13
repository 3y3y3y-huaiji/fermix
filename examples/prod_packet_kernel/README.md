# Production Drop-In C23 Packet Kernel (`prod_packet_kernel`)

Zero-dependency ISO C23 library showcase for Fermix's primary production wedge: write a safe, auditable binary packet kernel in Fermix (`packet_kernel.fmx`), emit a standalone `.h` + `.c` pair with **no runtime dependency** (no `fermix_std.c`, no `main()`), and drop it directly into C23 or Python (`ctypes`) host builds without requiring Fermix in the host toolchain.

> 零依赖 ISO C23 嵌入式协议头内核示例：使用 Fermix 编写安全可审计的数据包解析/校验内核，生成独立的 `.h` + `.c` 文件对（无需 `fermix_std.c` 运行时），直接接入 C23 与 Python (`ctypes`) 宿主构建，宿主环境无需安装 Fermix 编译器。

## Exported C ABI (`packet_kernel.fmx`)

- `PacketHeader` (`pub frozen struct`): `magic`, `version`, `payload_len`, `checksum` (`u32` / `uint32_t` fixed layout).
- `PacketStatus` (`pub enum`): `Ok`, `BadMagic`, `BadVersion`, `BadChecksum`, `PayloadTooLarge`.
- `packet_fnv_checksum(magic, version, payload_len, seed) -> u32`: deterministic FNV-1a-style header mixer.
- `packet_build_header(version, payload_len, seed) -> PacketHeader`: constructs a signed header with `"FMX1"` (`0x464D5831`) magic.
- `packet_validate_header(hdr, seed) -> PacketStatus`: validates magic, version (`1` or `2`), payload limit (`<= 65536`), and checksum.
- `packet_bump_len(inout hdr, delta, seed) -> PacketStatus`: mutates `hdr` in place via C23 `restrict` pointer and recomputes checksum, returning `PayloadTooLarge` without modifying `hdr` if the new length exceeds `65536`.

## 3-Step Drop-In Workflow / 三步零依赖接入流程

### Step 1: Emit Standalone ISO C23 `.h` + `.c` / 第一步：生成独立 C23 头文件与源码

```bash
./fermix1 emit --lib examples/prod_packet_kernel/packet_kernel.fmx /tmp/packet_kernel.c
# Produces /tmp/packet_kernel.h and /tmp/packet_kernel.c (zero runtime deps)
```

### Step 2: Consume Directly from ISO C23 / 第二步：C23 宿主直接编译调用

```bash
gcc -std=c23 -O2 -Wall -Wextra -Werror \
  -I/tmp \
  examples/prod_packet_kernel/host_c_demo.c /tmp/packet_kernel.c \
  -o /tmp/host_c_demo

/tmp/host_c_demo
```

### Step 3: Consume Directly from Python (`ctypes`) / 第三步：Python `ctypes` 宿主调用

Compile on the fly from the emitted C23 source:

```bash
python3 examples/prod_packet_kernel/host_python_demo.py --c-src /tmp/packet_kernel.c
```

Or build a shared library once and pass `--lib`:

```bash
gcc -std=c23 -O2 -shared -fPIC /tmp/packet_kernel.c -o /tmp/libpacket_kernel.so
python3 examples/prod_packet_kernel/host_python_demo.py --lib /tmp/libpacket_kernel.so
```
