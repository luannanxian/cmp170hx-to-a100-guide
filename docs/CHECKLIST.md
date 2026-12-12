# 单卡作业逐项打卡清单（Checklist）

> 每次只插一张待改卡；每项判据不通过立刻停手，严禁跳步。

## 阶段 A · 维护态与硬件接线
- [ ] 主板 BIOS 已开 `Above 4G Decoding` + `Re-Size BAR`，已关 `CSM` 与 `Secure Boot`
- [ ] Linux 处于无驱动维护态：`lsmod | grep -iE "nvidia|nouveau"` 为空，`lspci -s <BDF> -k` 显示 `pci-stub`
- [ ] **第一段接线**（彻底断市电）：仅接 `GND → SDA → SCL`，**`GP22(PEX_RST)` 悬空、NVVDD 采样线拔空**
- [ ] 上电验 Pico 串口 `p` 命令：`PEX GP22: func=5 ie=0 od=0 pue=0 pde=0 | sio oe=0 out=0`
- [ ] 确认 Pico 运行支持单卡 PMBus 采集/恢复的 `push3` 固件（避免旧版写死 MP2888B 恢复表；归还控制权后核对 `0x1F/0x21/0xE1`）

## 阶段 B · 只读体检与原厂备份（改 `DEVID` 前必做！）
- [ ] **防串卡红线**：每次上机/刷写前先核对本卡 `Serial (SN) / UUID` 与当前工作目录一致（多卡连刷或 CH341A 外刷前先读 `chip_before.bin` 查 SN，绝不凭记忆操作）
- [ ] 原厂 VBIOS 双备份：`nvflashk -i0 --save stock-20c2.rom` 与 BAR0 `0x300000` PROM shadow 前 1,044,480 B 逐字节一致
- [ ] 原厂 InfoROM 备份：`nvflash --pcisegbus <BDF> --auto --noconfirm --save stock-20c2.ifr`
- [ ] 连续两遍冷态 512 行 dump 逐字一致，已妥善异机归档
- [ ] 容量闸门确认：`FBP_DEFECTIVE` 恰好 2 bit（10/12 完好 FBP = 80 GiB）

## 阶段 C · 逐卡熔丝计划核验
- [ ] 起始空白 FF 行号、坏块掩码、`TPC_RECONFIG`、`C2/B79` 高 8 位、硬行现值**全部独立源自本卡 dump**
- [ ] `OPT_SYS_PIPE_DISABLE` 严格等于 `OPT_SYS_PIPE_DEFECTIVE & 0xFF`（**未 OR `GPC_DISABLE`**）
- [ ] 硬行严格只写增量 `delta`，**未触碰 `row 0/1` 与 `rows 6/7 bit 29 (ECC_EN_CONTROL)`**
- [ ] `DEVIDA = 0x20B5 (0x416a0942)` / `DEVIDB = 0x20B5 (0x416a0982)` 放在计划最后两行（同窗成对烧完）
- [ ] 已跑通 `ffcalc / fuseplan` 回放模拟 + `python3 scripts/burn_col_ff.py --plan plan.json --self-test cold1.json` 全项 PASS

## 阶段 D · 接 `PEX_RST`、猎窗与烧录
- [ ] **彻底断市电 ≥ 60 s** 后接上 `GP22 → PEX_RST`
- [ ] **1 秒无损 `PEX_RST` 接触自检**：先 `setpci -s <BDF> COMMAND=0x0002`，用 `750 mV` 安全电压发一次复位（`g 750 -40 750 -20 0 1 0 1 100 150 0 0`），确认 `COMMAND` 掉回 `0x0000`（证明 I2C 与 `PEX_RST` 均已导通；若仍为 `0x0002` 说明探针虚接，重顶后再试，切忌盲打）
- [ ] 裸发一次 `r` 复位验证 config space 掉线再恢复 → **再次彻底断市电 ≥ 60 s 冷启消除半初始化态**
- [ ] 命中三项全满金窗：`FUSECTRL=0xe0040000` + `DSOV=0` + `CRC=0x55` + `PLM=0xFFFFFFFF`
- [ ] 窗内先跑只读 dry-run 全部绿灯 → 再 `--commit` 烧写 → 逐行 32-bit 回读 + `0..487` diff 精确匹配
- [ ] 拷回烧后 dump → 跳过 `park` 直接关机 → **彻底断市电 ≥ 60 s** → 按 `PEX_RST → SDA/SCL → GND` 撤针

## 阶段 E · 跨刷 VBIOS + 纯软件补齐 InfoROM
- [ ] 冷启等待 128 GB BAR1 首次长 POST（3–5 分钟，切勿强断电）
- [ ] 确认 `10de:20b5` + `Region 1 [size=128G]` → 交互终端核对版本号后直接用 **Linux 官方 `nvflash 5.867`**（推荐，无需 Windows/nvflashk）或 `nvflashk` 执行 `-i0 -6` 刷官方 `92.00.A0.00.03`
- [ ] 刷完**彻底断市电 ≥ 60 s 冷启**
- [ ] 纯净无驱动维护态（停掉 GPU 监控进程、无 `/dev/nvidiactl`）下运行 `patch-inforom --enable-ecc --dry-run` 核对 15→17 对象并归档 `original.ifr`
- [ ] 正式 `--flashinforom` + 新鲜 `--save readback.ifr` 确认 **17/17 对象 SHA-256 逐字节一致**（用官方 `nvflash 5.867` 可在同一次无驱动 Linux 维护态内顺序完成 InfoROM 0-diff 修补与 `-6` VBIOS 跨刷）
- [ ] 恢复正式驱动引导后**彻底断电冷启 ≥ 30–60 s**

## 阶段 F · 终极毕业验收
- [ ] `nvidia-smi`：`NVIDIA A100 80GB PCIe` / `81920 MiB` / `92.00.a0.00.03` / `Volatile Uncorr. ECC = 0`
- [ ] `nvidia-smi -q -d ECC` 与 `nvidia-smi -q | grep -A 15 "Remapped Rows"`：`ECC Mode: Enabled / Enabled`，全部 SRAM & DRAM 计数为 `0`，`Max 640 bank(s)`
- [ ] `lspci -vv`：`LnkSta: 16GT/s, Width x16`、`Region 1 [size=128G]`
- [ ] `nvidia-smi mig -i <idx> -lgip`（注意 `-i` 须放在 `mig` 之后）：`1g.10gb` 8/8 free；5×NVDEC / NVJPG / OFA 可用
- [ ] 8192² 全精度 GEMM 达标 + 76 GiB 显存满扫 0 错块 + `dmesg` 全程 `0 Xid / 0 AER`
- [ ] （可选）官方驱动 `romOverride` 降压 + `scripts/set_uv.py --pci auto` 生效，待机 `P8 ~41 W`
- [ ] （可选·多卡扩展）混插 12/12 P2P 与可逆 `1728 MHz` HBM 提频见 [MULTI_GPU_AND_1728MHZ.md](MULTI_GPU_AND_1728MHZ.md)
