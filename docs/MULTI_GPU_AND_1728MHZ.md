# 扩展实战补充：多卡混插 P2P、1728 MHz 满血 HBM2e 与 EPYC 防漂移降压

> 本文档为本 Fork 在上游 [README.md](../README.md) 单卡完全体教程基础上的**多卡与极限满血扩展**，全部内容均已在 **AMD EPYC + Debian 13 (6.12) + `615.71.09` 开源驱动** 实机上先后通过 **混插（1×A100 + 3×CMP 170HX）** 与 **全员 4×满血 A100 80GB PCIe（126 + 112 + 108 + 108 = 454 SM / 320 GiB）** 完整验证，稳定用于 4 卡张量并行（TP=4）vLLM 推理。

---

## 一、多卡混插架构总览（1×A100 + 3×CMP 170HX）

在多卡同机混插 **改制 A100 80GB PCIe（`10de:20b5`）** 与 **FF 解锁 80 GiB CMP 170HX（`10de:20c2`）** 时，原版单卡方案会遇到三个典型问题：

| 问题 | 根因 | 本 Fork 实测方案 |
|---|---|---|
| **1. `A100 ↔ 170HX` 双向 P2P 静默失败** | 改制 `0x20B5` 仍保留出厂硬熔丝 `0x00821030 = 1 (P2P_SECURE)` 与锁定态 `0x0013affc = 0xffffff8f`，普通 P2P 补丁只匹配 `0x20C2` | 使用 [`luannanxian/cmpunlocker`](https://github.com/luannanxian/cmpunlocker)（分支 `cmp170hx-gen4-615.71.09`）实现 **12/12 全双向 Mailbox P2P**（原厂真 A100 自动跳过） |
| **2. 改制 A100 显存被 VBIOS 锁在 `1512 MHz`** | A100 80GB PCIe VBIOS 标称 `1512 MHz`（实测 ~1669 GB/s），但板载物理颗粒原厂为 CMP 170HX 的 `1728 MHz` | 使用 `a100_hbm_ctl.ko` + [`scripts/a100-hbm-clock`](../scripts/a100-hbm-clock) 运行期平滑拉回 **`1728 MHz`**（实测 **`1941.5 GB/s`**，随时可回退 `1512 MHz`） |
| **3. EPYC 跨重启总线号漂移 + 混插误改 170HX** | EPYC 平台跨重启可能交换相邻槽位 BDF（如 `41:00.0 ↔ 42:00.0`）；且 `set_uv.py --all` 会把 170HX 功耗墙一并改掉 | `a100-overrides.conf` 写入多候选 BDF；[`scripts/set_uv.py`](../scripts/set_uv.py) 增加 **`--pci auto`** 仅匹配 `10de:20b5` |

---

## 二、12/12 全双向 Mailbox P2P 与单卡精准冷启 Gen4 x16

完整内核驱动补丁与自动化脚本托管于：[`luannanxian/cmpunlocker`](https://github.com/luannanxian/cmpunlocker)（分支 `cmp170hx-gen4-615.71.09`）。

### 核心机制
1. **改制 `0x20B5` 精准 P2P 解锁（不影响真 A100）**：
   - 在 `kernel_gsp.c` 启动 GSP 前检测：仅当设备为 `0x20B5` **且** 硬件熔丝 `0x00821030 != 0` **且** `0x0013affc != 0xffffffff` **且** 启用了 `ForceP2P` 时，通过 SEC2 最小化开启 3 个 PLM（`WPR_CFG 0x1fa7cc` / `WPR 0x1fa7c4` / `TRAP31_PLM 0x12277c`）并清理临时 WPR2，随后由 `kern_bus_gm200.c` 为该卡装填 Trap 31。
   - 出厂真 A100 的 `0x00821030 == 0`，完全不会触发该路径。
   - 配合 `/etc/modprobe.d/cmp170hx-p2p.conf`：
     ```text
     options nvidia NVreg_RegistryDwords="ForceP2P=0x11"
     ```
2. **单卡精准冷启 Gen4 x16 提速（`cmp170hx-gen4-boot.sh`）**：
   - 逐卡检查 PCIe 速率，仅对未达到 Gen4 的 `0x20c2` 卡做 sysfs `unbind/bind`（不卸载 `nvidia.ko`，不碰已经 Gen4 的卡，也不碰 `0x20b5` A100）。
3. **实测验收**：
   - **混插阶段（1×A100 + 3×CMP 170HX）**：4 卡全部 `Gen4 x16`，`cuMemcpyPeer` 64 MiB 全向校验 **`12/12 PASS`**（`20.17–24.10 GB/s`，`0 Xid / 0 AER`）。
   - **4×全满血 A100 阶段（126 + 112 + 108 + 108 = 454 SM / 320 GiB）**：4 卡原生冷启 **`Gen4 x16` + `128G BAR1`**，`cuMemcpyPeer` 128 MiB 全向校验 **`12/12 PASS`**，实测单向带宽 **`25.16–26.53 GB/s`**，`0 Xid / 0 AER`。

---

## 三、可逆 `1728 MHz` HBM2e 满血提频（`1512 ↔ 1728 MHz`）

CMP 170HX 原厂运行在 `1728 MHz` HBM2e，跨刷 `92.00.A0.00.03` A100 VBIOS 后会被压到 `1512 MHz`（带宽从 ~1940 GB/s 降至 ~1669 GB/s）。

### 工作原理（不动 SPI / 随时可回退）
- 内核辅助模块 `a100_hbm_ctl.ko`（位于 [`luannanxian/cmpunlocker`](https://github.com/luannanxian/cmpunlocker)）借助驱动已打开的 `TRAP31_PLM` 解锁 `HBM_PLL_PLM (0x009a3c7c = 0xffffffff)`；
- 以 `±2 ndiv`（每步 `±54 MHz`）平滑步进切换 `1512 MHz (0x00013801)` ↔ `1728 MHz (0x00014001)`；
- 每步均校验 **20/20 个活跃 FBPA** 锁相状态，任一分区未锁相即自动回滚。

### 部署与日常命令
```bash
sudo install -m 0755 scripts/a100-hbm-clock /usr/local/sbin/a100-hbm-clock
sudo install -m 0644 scripts/a100-hbm-1728.service /etc/systemd/system/a100-hbm-1728.service
sudo systemctl daemon-reload
sudo systemctl enable --now a100-hbm-1728.service

# 日常查看与随时回退
sudo a100-hbm-clock status   # 核对真实寄存器 coeff=0x00014001 (1728 MHz)
sudo a100-hbm-clock 1512     # 随时回退原厂 1512 MHz
sudo a100-hbm-clock 1728     # 重新拉回 1728 MHz
```

### 实测数据（单卡 112 SM + 四卡 454 SM 满载长稳）
- **真实显存带宽（`cuMemcpyDtoD`）**：`1668.7 GB/s (1512 MHz)` → **`1941.5 GB/s`（`1808.2 GiB/s`，`1728 MHz`，+16.4%；4 卡聚合带宽 ~7.76 TB/s）**
- **74 GiB × 3 轮全显存校验压测**：**`0` 错块**，Volatile & Aggregate SRAM/DRAM ECC 计数全 **`0`**，`0 Xid / 0 AER`。
- **4×A100 生产长稳验证**：4 卡全部 `20/20 FBPA` 稳锁 `1728 MHz`（`coeff=0x00014001`），加载 `~316 GiB` vLLM TP4 权重连续运行 11+ 小时，全部 4 卡 ECC 均为 **`0 CE / 0 UE`**。

---

## 四、混插环境 `romOverride` 一键生成与 112 SM 实测收益

### 1. 离线生成 6 个 `ovr_*.bin`（共 144 字节）
本仓库新增 [`scripts/gen_ovr.c`](../scripts/gen_ovr.c)，直接链接 [`Zagitta/gpu-unlock`](https://github.com/Zagitta/gpu-unlock) 的 `kernel/gpu_unlock/vbios.c` 即可离线生成：

```bash
gcc -O2 -Wall -Wextra -I/path/to/gpu-unlock/kernel/gpu_unlock \
    -o gen_ovr scripts/gen_ovr.c /path/to/gpu-unlock/kernel/gpu_unlock/vbios.c

sudo mkdir -p /lib/firmware/nvidia/a100-overrides
sudo ./gen_ovr A100_80GB_PCIe_P1001_SKU230_92.00.A0.00.03_full_spi.rom \
    /lib/firmware/nvidia/a100-overrides
```

### 2. 防 EPYC 总线号漂移 + 突破内核 1024 字节上限（必看！）
- ⚠️ **Linux `module_param_string` 1024 字节硬上限**：多卡使用长路径 `a100-overrides/ovr_00.bin` 写入 6 个候选 BDF 时，整串长达 ~1850 字节，驱动加载时会直接报错 `NVreg_RegistryBinaryFilePerDevice: string parameter too long` 并整条丢弃！
- **已验证解法（短路径 `/lib/firmware/nvidia/a/0..5`）**：
  ```bash
  sudo mkdir -p /lib/firmware/nvidia/a
  for i in 0 1 2 3 4 5; do
      sudo cp /lib/firmware/nvidia/a100-overrides/ovr_0${i}.bin /lib/firmware/nvidia/a/${i}
  done
  ```
  - `/etc/modprobe.d/a100-overrides.conf` 改写为 `romOverride00=a/0;...;romOverride05=a/5;`（见 [`scripts/a100-overrides.conf.example`](../scripts/a100-overrides.conf.example)），6 个候选 BDF 总长仅 **~750 字节 < 1024 字节**，4 张 A100 全部一次生效！
  - 使用更新后的 [`scripts/initramfs-hook-a100-overrides.example`](../scripts/initramfs-hook-a100-overrides.example) 并执行 `sudo update-initramfs -u -k "$(uname -r)"` 同步打入 `initrd`。
- **降压超频 vs 真·降压省电调校**（使用 [`scripts/set_uv.py`](../scripts/set_uv.py) 的 `--pci auto`）：
  - 注意：`--offset 120 --pl 300`（不锁频）本质是**同功耗超频到 `1530 MHz`**，满载仍会顶到 300 W；想真正降功耗降温，需配合**降低 `--pl`** 或 **锁核心上限 `nvidia-smi -lgc 210,1410`**：
  ```bash
  # ① 满血算力档（同功耗超频至 1530 MHz）
  sudo python3 /usr/local/bin/set_uv.py --pci auto --offset 120 --pl 300

  # ② 低温均衡档（省电 ~50 W/卡）
  sudo python3 /usr/local/bin/set_uv.py --pci auto --offset 120 --pl 250

  # ③ 超低功耗 LLM Decode 档（4 卡总功耗墙 600 W，配合 1728 MHz HBM 带宽 Decode 基本不掉速）
  sudo python3 /usr/local/bin/set_uv.py --pci auto --offset 120 --pl 150
  ```

### 3. 112 SM 实卡 + `1728 MHz` HBM 算力实测（8192² GEMM，0 NaN / 0 ECC）

| 档位 | FP64 | FP32 | TF32 | BF16 | FP16 |
|---|---:|---:|---:|---:|---:|
| 原厂（`300 W / +0 MHz`） | 16.68 TFLOPS | 19.44 TFLOPS | 110.70 TFLOPS | 230.44 TFLOPS | 220.30 TFLOPS |
| 低温省电（`250 W / +120 MHz`） | 16.37 TFLOPS | 19.59 TFLOPS | 95.03 TFLOPS | 224.10 TFLOPS | 203.99 TFLOPS |
| **全能满血（`300 W / +120 MHz`）** | **17.53 TFLOPS** | **19.61 TFLOPS** | **115.61 TFLOPS** | **240.72 TFLOPS** | **228.95 TFLOPS** |

---

## 五、全员硬解完成后：清理旧 `20c2` 残留补丁（极简生产态）

当机箱内所有 CMP 170HX 全部硬解为 `10de:20b5` 后，建议彻底清理早期 `20c2` 遗留服务与 `modprobe.d` 配置，保持零多余第三方模块的最稳生产态：
- 停用并移除 `cmp170hx-gen4-boot.service`（4 卡现已硬件原生冷启 Gen4 x16，不再需要软件 unbind/bind）
- 清理残留的 `gpu-unlock*.conf`、`zz-cmp170hx-verify-only.conf` 等旧配置，并执行 `sudo update-initramfs -u -k "$(uname -r)"`
- 最终 `/etc/modprobe.d/` 仅需保留：`nvidia.conf`、`cmp170hx-p2p.conf`（`ForceP2P=0x11`）、`a100-overrides.conf`（短路径 `a/0..5`）

---

## 六、配套 Pico 2 烧录器固件与自动化规划工具

如果你需要开箱即用的 RP2350（Pico 2）烧录固件、512 行全量 `AUDIT` 与自动化熔丝计划推导器（含 227 项单元测试），可配合参考：
- [`luannanxian/cmp170hx-pico2-kit`](https://github.com/luannanxian/cmp170hx-pico2-kit)
