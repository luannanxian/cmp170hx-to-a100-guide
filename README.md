# CMP 170HX 8GB → 满血 A100 80GB PCIe 完整实战教程

> **适用对象**：NVIDIA CMP 170HX 8GB（`10de:20c2`，GA100 核心，硬件板载 10 颗完好 FBP / 80 GiB HBM2e）
> **最终形态**：**零拆卡、零编程器、零第三方内核驱动补丁**——纯原厂官方开源驱动直认 **NVIDIA A100 80GB PCIe（`10de:20b5`）**，解锁 **124–126 SM**、**80 GiB HBM2e**、**128 GB BAR1**、**PCIe Gen4 x16**、**全速 FP64 / TF32 / BF16 / FP16 / INT8**、**5×NVDEC + NVJPG + OFA**、**MIG 8/8**、**全栈原生硬件 ECC（HBM2e 显存 + L2 高速缓存 + SM/片上 SRAM 全部 `nvidia-smi` 可观测，零显存扣减）+ Hardware Row Remapper**，并支持纯官方驱动内存级降压超频。
> **风险与合规声明**：
> 1. 本流程涉及 **1.8V 硬件飞线、VRM 电压毛刺注入（VFI）、OTP 熔丝永久烧录、跨刷 VBIOS 与修补 InfoROM**，操作失误有永久损卡风险。**每张卡必须逐卡独立推导熔丝计划，严禁跨卡照抄任何熔丝数值。**
> 2. 本仓库**仅包含中文实战文档与原创辅助脚本**，**不包含**任何 NVIDIA 专有固件、VBIOS ROM、InfoROM 或闭源刷写工具二进制文件；所有上游工具均以官方/开源仓库链接明确标注与致谢（详见 [§十五、引用与致谢](#十五引用与致谢references--credits)）。

## 仓库目录结构

```text
.
├── README.md                                  # 完整实战教程（本文档）
├── docs/
│   ├── CHECKLIST.md                           # 单卡作业 1 页逐项打卡验收清单
│   └── MULTI_GPU_AND_1728MHZ.md               # [Fork 扩展] 多卡混插 12/12 P2P、1728 MHz 满血 HBM 与 EPYC 防漂移降压
├── firmware/
│   └── push3/                                 # [Fork 扩展] 预编译 RP2350 / Pico 2 push3 固件（来自 CiMP 上游，附 SHA256SUMS.txt）
│       ├── pico2-rp2350a-push3.uf2            # 标准 Raspberry Pi Pico 2 (RP2350A)
│       ├── pico2w-rp2350a-push3.uf2           # Raspberry Pi Pico 2 W (RP2350A)
│       ├── rp2350b-push3.uf2                  # RP2350B 开发板
│       ├── manifest.json                      # 构建溯源元数据
│       ├── SHA256SUMS.txt                     # 官方校验和
│       └── README.md                          # 上游固件说明
├── scripts/
│   ├── burn_col_ff.py                         # FF 池 + 硬行列熔丝（Column Fuse）增量单窗安全烧写脚本（含多重防呆联锁）
│   ├── plan-col-ff.example.json               # 烧写计划 JSON 结构示例模板（严禁直接烧录，须由本卡 cold1 独立推导）
│   ├── gen_ovr.c                              # [Fork 扩展] 离线一键生成 6 个 romOverride 补丁（ovr_00..05.bin）的 C 工具
│   ├── set_uv.py                              # 纯 Python 标准库 NVML 一键降压/功耗墙工具（已增强 --pci auto 仅匹配 10de:20b5）
│   ├── a100-undervolt.service                 # 轻量 systemd 开机自启降压模板
│   ├── a100-overrides.conf.example            # 纯官方驱动 NVreg_RegistryBinaryFilePerDevice 配置模板（含多 BDF 防漂移示例）
│   ├── initramfs-hook-a100-overrides.example  # Ubuntu/Debian initramfs 早载固件打包钩子模板
│   ├── a100-hbm-clock                         # [Fork 扩展] 改制 A100 可逆 1512 <-> 1728 MHz HBM2e 提频控制脚本
│   └── a100-hbm-1728.service                  # [Fork 扩展] 开机自动恢复 1728 MHz HBM2e 的 systemd 服务模板
└── LICENSE                                    # MIT License
```

---

## 一、改装前后对比与硬件能力边界

| 项目 | 出厂 CMP 170HX 8GB | 改装后满血 A100 80GB PCIe（终极完全体） |
|---|---|---|
| PCIe ID / 设备名 | `10de:20c2`（CMP 170HX） | **`10de:20b5`**（NVIDIA A100 80GB PCIe） |
| 可用显存 | 8 GiB（被熔丝屏蔽） | **80 GiB HBM2e（`81920 MiB`）**（10/12 FBP 物理硬上限，开 ECC 零容量扣减） |
| 计算单元（SM） | 70 SM | **124–126 SM**（按单卡物理坏块天花板，高于市售 108 SM） |
| BAR1 映射空间 | 小 BAR | **128 GB BAR1** |
| PCIe 链路 | Gen1/Gen2 受限 | **PCIe Gen4 x16**（直插主板实测 H2D ~25 GB/s / D2H ~26 GB/s） |
| 算力速率限制 | 多项限速开启 | **全精度满速**（FP64 ~18.5–19.7 / FP32 ~20.6–21.5 / TF32 ~114 / BF16 ~242–248 TFLOPS） |
| 媒体引擎 / MIG / vGPU | 屏蔽 | **5×NVDEC + 1×NVJPG + OFA**、**MIG 8/8（`1g.10gb`）**、vGPU / Row Remapper（`Max 640 bank`） |
| 全栈硬件 ECC | 关闭 | **HBM2e DRAM（20 分区侧带 `0x41`）+ L2 高速缓存 + SM/片上 SRAM 全部开启**，`nvidia-smi` 原生显示 `ECC Mode: Enabled` 且所有 CE/UCE 计数实时可观测 |
| 驱动程序 | 需补丁 / 受限驱动 | **纯官方原版开源驱动直认**（推荐 `nvidia-driver-615/620-open`，免任何内核补丁，换机即插即用） |

### 必须提前了解的三条硬件边界
1. **80 GiB 是物理硬上限**：常见 170HX 8GB 批次 `FBP_DEFECTIVE` 有 2 个物理缺陷 FBP（10/12 完好），GA100 按整 FBP 交错寻址，**无法解出 88 / 92 / 96 GiB**；**开动前必须先读本卡缺陷寄存器确认完好 FBP = 10**（若遇到 8 FBP / 64 GiB 批次，不得直接套用 80GB VBIOS）。
2. **全栈硬件 ECC 已可纯软件免拆机补齐（无需 CH341A 编程器！）**：
   - 仅烧完 `OPT_ECC_EN` + 刷 A100 VBIOS 时，20 分区 HBM2e 侧带 ECC 已在硬件生效，但因出厂 InfoROM 缺少 `EEN`/`ECC` 对象，`nvidia-smi` 会报 `ECC: N/A`；
   - 在无驱动维护态下通过官方 **`nvflash --flashinforom`** 纯软件给本卡原厂 InfoROM 同步 `IMG` PCI ID 并追加 `EEN(enabled)` + `ECC`（**只改 InfoROM 区、不动 VBIOS、零拆卡**），冷启后纯官方驱动即自动点亮 **HBM2e 显存 + L2 高速缓存 + SM/片上 SRAM 全栈原生 ECC** 与 **Hardware Row Remapper**。
3. **两项普通熔丝无法永久开启的能力**：
   - **多卡 PCIe P2P**：`NV_P2P` 在硅片上没有 undo 撤销位，无法靠常规 FF/硬行熔丝开启（强烧高危 IFF 窗极易变砖，强烈不推荐）；单卡用不到，未来双卡同机若真需要 P2P，可在软件层按需开启（见 §十三）。
   - **不可达硬件项**：10-bit PCIe Tags（无 undo 位）、NVENC / 显示输出 / RT Core（GA100 芯片物理不存在）。

---

## 二、全流程鸟瞰

```text
[1] 准备 Linux 维护态 + 主板 BIOS 设置（单卡作业）
        ↓
[2] 两段式接线（先不接 PEX_RST）→ 验 Pico 防倒灌固件 → 只读体检 + 原厂 ROM/InfoROM 备份
        ↓
[3] 根据本卡冷态 dump 独立推导「一窗大满贯」熔丝计划 + 离线自检
        ↓
[4] 断市电接上 PEX_RST → 裸发一次复位验证 → 断市电 ≥60s 冷启
        ↓
[5] 三维猎窗命中金窗（DSOV=0 + CRC=0x55 + PLM=0xFFFFFFFF）并自动持窗
        ↓
[6] 窗内只读 dry-run 复核 → --commit 一窗烧完（金丝雀 → FF → 8行硬行 → DEVID压轴）
        ↓
[7] 跳过 park 直接关机 → 断市电 ≥60s → 撤干净探针
        ↓
[8] 冷启（首次 128G BAR1 POST 约 3–5 分钟）→ 跨刷官方 A100 80GB VBIOS → 再断市电 ≥60s
        ↓
[9] 保持无驱动维护态 → 纯软件 nvflash --flashinforom 补齐 InfoROM（IMG + EEN + ECC）+ 回读校验 → 断电冷启
        ↓
[10] 恢复纯官方开源驱动 → 6 项毕业验收（含全栈 ECC 寄存器实测）→（可选）romOverride 内存级降压超频
```

> 熟练掌握猎窗后，单张卡从体检到全功能毕业可在 **1–2 小时** 内完成（实测最快猎窗 **2 分 29 秒 / 2 发命中**，单窗一次性烧完 32 行熔丝）。操作前可配合打印/对照 [docs/CHECKLIST.md](docs/CHECKLIST.md)。

### 两条起点路线与实战提速对照（全新 8GB 矿卡 vs 已 FF 解锁 80GB 卡）

| 环节 | 路线 A：全新未解锁 8GB 矿卡（`20c2`，8 GiB / 70 SM） | 路线 B：已 FF 解锁 80GB 卡（`20c2`，已开 80 GiB / 满 SM / Gen4） |
|---|---|---|
| **[2] 体检与备份** | 必查 `FBP_DEFECTIVE`（确认 10/12 完好 FBP = 80 GiB，遇 64 GiB 批次止步），备份原厂 ROM / InfoROM / `cold1.json` | 同样必查 `SN / UUID` 防串卡并双备份原厂 ROM / InfoROM / `cold1.json` |
| **[3] & [6] 烧录内容** | **一窗大满贯（~30–32 行）**：金丝雀 → ~21 行 FF 解锁（显存/SM/Gen4/MIG/5×NVDEC/NVJPG/OFA/RECONFIG/全速算力）→ 8 行硬行（FP64/ECC/Remapper）→ 2 行 `DEVIDA/B` 压轴 | **10 行精准增量**：跳过已生效的 FF 块，仅烧 **8 行硬行**（`rows 2,3,6,7,22,23,48,49`）+ **2 行 FF 改标 `DEVIDA/B`**（`20b5/20b5`） |
| **[4] 测 `PEX_RST`** | **实战提速（两条路线通用）**：可用 `setpci -s <BDF> COMMAND=0x0002` + `750 mV` 安全 `g` 复位看是否掉回 `0x0000`，1 秒同时验通 I2C 与 `PEX_RST` 且不留裸 `r` 半初始化态，省一次冷启 | 同左（若仍为 `0x0002` 说明探针虚接，重顶后再打） |
| **[5] 猎窗策略** | 首张卡按三维搜索或谷值猎手摸出甜点；同台架第 2 张起直接从前卡甜点邻域小步微调（实测 1–2 发即中） | 同左 |
| **[8] & [9] 刷 ROM & InfoROM** | **实战提速（两条路线通用）**：`20b5` 冷启进 Linux 无驱动维护态后，用官方 **`nvflash 5.867`** **先补 InfoROM（0-diff 校验）→ 同开机周期直接 `-i0 -6` 跨刷 A100 VBIOS** → 最后只冷启 1 次（告别 Windows 与 `nvflashk`，少等一次 3–5 分钟长 POST） | 同左（也可按上图分两次冷启，安全等价） |
| **[10] 驱动与收尾** | 单卡直接装纯官方开源驱动 + `romOverride` 降压；多卡 TP 并行参考 [docs/MULTI_GPU_AND_1728MHZ.md](docs/MULTI_GPU_AND_1728MHZ.md) | 全员转 `20b5` 后记得清理旧 `20c2` 遗留服务与 `gpu-unlock*.conf`（见 [MULTI_GPU_AND_1728MHZ.md §五](docs/MULTI_GPU_AND_1728MHZ.md)） |

---

## 三、软硬件前置准备

### 1. 硬件清单
- **测试主机（推荐带 BMC/IPMI）**：Linux（Ubuntu/Debian），直插主板 PCIe Gen4 x16 插槽（**尽量不要用延长线**，避免降速或信号不稳）。带 BMC 可自动化硬断电猎窗，效率极高；无 BMC 也可手动电源/智能插座配合。
- **单卡作业**：整个过程机箱内**只插一张待改卡**，避免 BDF 错认或刷错卡。
- **控制板**：基于 **RP2350** 的 Pico 开发板（用于 I2C/PMBus 控制 VRM 与精确时序触发 `PEX_RST`），刷入支持 **关闭 GP22 输入缓冲（规避 RP2350-E9 漏电）**、**单卡 MP2888B VRM 寄存器采集/恢复** 与 **`p` 诊断命令** 的定制 `push3` 固件（150 MHz）。本 Fork 已在 [firmware/push3/](firmware/push3/) 中直接附带上游预编译 UF2（`pico2-rp2350a-push3.uf2` / `pico2w-rp2350a-push3.uf2` / `rp2350b-push3.uf2`）与 `SHA256SUMS.txt`。
- **连接线 / 探针**：仅需 4 根线（`GND`、`SDA`、`SCL`、`PEX_RST`），附带短接/焊盘飞线夹具。

### 2. 主板 BIOS 必设项
- `Above 4G Decoding`：**Enabled**
- `Re-Size BAR Support`：**Enabled**（支撑 128 GB BAR1 重排）
- `CSM Support`：**Disabled**（纯 UEFI 启动）

### 3. 推荐开源软件工具链（2026-12 最新成熟生态）
- **一站式台架套件（强烈推荐新手直接参考）**：[`darkmaniac7/cmp170hx-8gb-vfi-tools`](https://github.com/darkmaniac7/cmp170hx-8gb-vfi-tools)（**CiMP v2.2.0**）
  - 集成 7 阶段终端向导（`./cimp start`）、Web 实时监控面板 Observer v2（`./cimp observe`）、分析式谷值猎手（`trough_hunter.py`）、离线熔丝规划器（`fuseplan`）、交互式防呆烧录器（`vfi_burn.py`）、`./cimp a100`（一键拉取校验工具包、跨刷、纯软件 InfoROM 修补）以及 `./cimp media test` / `./cimp mem` 验收工具。
- **底层独立项目**：
  - VFI 底层固件与主机库：[`dalzyu/pico-ga100vfi`](https://github.com/dalzyu/pico-ga100vfi)
  - 熔丝地图与回放模拟器：[`sayhellotojungle/cmp170hx-ffcalc`](https://github.com/sayhellotojungle/cmp170hx-ffcalc)
  - 跨 ID 刷写补丁工具：[`y0usaf/nvflashk-linux`](https://github.com/y0usaf/nvflashk-linux)
  - 纯软件 InfoROM 修补工具：CiMP 内置 `tools/cimp/cimp_a100.py` 或同源 [`sczhengyabin/a100-unlock-lite/pull/2`](https://github.com/sczhengyabin/a100-unlock-lite/pull/2)（源自 [`Zagitta/gpu-unlock`](https://github.com/Zagitta/gpu-unlock) 3.0）
- **需用户自行获取的官方工具与固件**：
  - 官方 Linux x86-64 `nvflash`（v5.867+，用于 `--save xxx.ifr` 与 `--flashinforom`）
  - 官方签名 A100 80GB PCIe 完整 SPI ROM：`A100_80GB_PCIe_P1001_SKU230_92.00.A0.00.03_full_spi.rom`（Device ID `0x20B5`，Project `1001-0230`）

### 4. 将 Linux 主机切入「无驱动维护态」
猎窗、读熔丝、烧熔丝、刷 VBIOS、补 InfoROM 期间，显卡**严禁被 `nvidia` / `nouveau` 驱动接管**。

1. 新建驱动硬屏蔽 `/etc/modprobe.d/blacklist-nvidia-vfi.conf`（用 `install ... /bin/false` 防止任何关联服务误拉起）：
   ```text
   blacklist nvidia
   blacklist nvidia_drm
   blacklist nvidia_modeset
   blacklist nvidia_uvm
   blacklist nouveau
   install nvidia /bin/false
   install nvidia_drm /bin/false
   install nvidia_modeset /bin/false
   install nvidia_uvm /bin/false
   install nouveau /bin/false
   ```
2. 编辑 `/etc/default/grub`，在 `GRUB_CMDLINE_LINUX_DEFAULT` 中加入：
   ```text
   iomem=relaxed pci=noaer pci-stub.ids=10de:20c2
   ```
   > 确认内核 Secure Boot / lockdown 处于关闭态（`/sys/kernel/security/lockdown` 为 `[none]`），否则无法映射 BAR0 寄存器。
3. 更新并重启：
   ```bash
   sudo update-grub && sudo update-initramfs -u -k all
   sudo reboot
   ```
4. 开机验收维护态：
   - `lsmod | grep -iE "nvidia|nouveau"` 输出为空；
   - `lspci -Dn | grep 10de` 显示 `<BDF> ... 10de:20c2`；
   - `lspci -s <BDF> -k` 显示 `Kernel driver in use: pci-stub`。

---

## 四、硬件接线与 GP22（1.8V `PEX_RST`）保命铁律

> **这是整套流程最容易烧硬件的地方，请逐条死守！**

1. **为什么 GP22 极度危险？**
   - 显卡侧 `PEX_RST_BUF*` 是 **1.8V** 网络，而 RP2350 I/O 是 **3.3V**；且 RP2350 芯片存在著名的 **E9 勘误（输入缓冲开启时引脚漏电抬压）**。
   - 因此 GP22 **绝对禁止推挽输出 3.3V 高电平**，只能开漏方式「拉低（`oe=1, out=0`）→ 高阻释放（`oe=0`）」，且**必须关闭输入缓冲（`ie=0`）**。
2. **两段式接线法（强烈推荐，零误伤）**：
   - **第一段（只读体检与备份期）**：整机**彻底断市电** → 只接 **`GND → SDA(GP0) → SCL(GP1)`** 三线；**`GP22(PEX_RST)` 悬空不接卡、NVVDD 采样线拔空** → 上电开机。
   - **验证 Pico 固件与引脚状态**：向 Pico 串口发送诊断命令 `p`，**必须**回读完全一致：
     ```text
     PEX GP22: func=5 ie=0 od=0 pue=0 pde=0 | sio oe=0 out=0
     ```
     只要 `ie`、`oe`、`out` 任一不为 `0`，立即停手检查固件，严禁接卡！
   - **第二段（开窗猎窗前）**：确认上述全绿且已完成 ROM 备份与熔丝计划后，整机**彻底断市电 ≥ 60 秒**，再接上最后一条 **`GP22 → PEX_RST`**。
3. **带电与插拔顺序铁律**：
   - 任何接针、拆针、焊接前**必须彻底拔市电**；
   - **接针顺序**：`GND → SDA/SCL → PEX_RST`；
   - **拆针顺序**：`PEX_RST → SDA/SCL → GND`；
   - **刷写或重启 Pico 固件时，GP22 必须物理断开**，否则卡会被按死在复位态甚至损伤 1.8V 缓冲芯片；
   - 猎窗期间 **NVVDD 采样线必须拔空**（切勿把 `PEX_RST` 错接到采样脚，否则几百发空转、复位从未触发；仅做短时 ADC 标定时才临时接采样线）。
4. **接完 `PEX_RST` 后必做一次复位验证（且验证完必冷启）**：
   - 上电后先 `setpci -s <BDF> COMMAND=0x0002` 打开内存解码，向 Pico 裸发一次 `r`（100 ms 复位脉冲），同时高频轮询 config space：看到掉线出现 `0xffffffff` 后在 ~0.5–1 s 内恢复 `0x20c210de`，即证明复位链路真实有效。
   - ⚠️ **关键避坑**：裸发 `r` 会把卡留在**半初始化态**（config 可读但 BAR0 全 `0xffffffff`，工具会误报 poisoned），普通 `reboot` 救不回，**复位验证完成后必须彻底断市电 ≥ 60 秒冷启**消除！

---

## 五、步骤 1：只读体检 + 原厂 ROM & InfoROM 备份

> 在第一段接线（未接 `PEX_RST`）上电后即可一次性做完，全程纯只读。

### 1. 原厂 VBIOS & InfoROM 备份（**必须在改 `DEVID` 之前完成！**）
改完 `DEVID` 变为 `20b5` 后，原厂 `20c2` ROM 无法再按原状态完整读出，因此务必提前备份：
```bash
# 备份 1：nvflashk 读取 SPI VBIOS ROM（约 1,044,480 字节）
sudo ./nvflashk -i0 --save stock-20c2.rom

# 备份 2：BAR0 偏移 0x300000 起只读导出 1 MB PROM 影子（1,048,576 字节）
# 校验：两者前 1,044,480 字节必须逐字节完全一致！

# 备份 3（推荐顺手完成）：官方 nvflash 读取原厂 InfoROM（约 43 KB）
sudo ./nvflash --pcisegbus <BDF> --auto --noconfirm --save stock-20c2.ifr

# 预检目标 A100 80GB ROM 可被正确解析（期望 0x20B5 / Project 1001-0230）
sudo ./nvflashk --version A100_80GB_PCIe_P1001_SKU230_92.00.A0.00.03_full_spi.rom
```

### 2. 冷态熔丝全量导出（连续读两遍核对逐字一致）
导出 512 行熔丝及全部缺陷/状态寄存器保存为 `cold1.json`，重点核查以下 4 项：
1. **容量闸门**：检查 `FBP_DEFECTIVE` 是否恰好有 **2 个坏位**（10/12 完好 FBP = **80 GiB**）；若非 10 颗完好 FBP，立刻停手重估方案。
2. **SM 天花板**：记录 `GPC_DEFECTIVE`、`PES_DEFECTIVE`、`TPC_DEFECTIVE[0..7]`、`TPC_RECONFIG[0..7]` 与 `SYS_PIPE_DEFECTIVE`（常见 1–2 颗坏 TPC，对应 **126 SM** 或 **124 SM**）。
3. **空白 FF 池起点**：扫描 `rows 222..486`，找到最后一条非零行号，下一行即为本卡空白 FF 起始行（不同卡差异很大，常见 `row 295`～`330+`）。
4. **单卡专属基线值**：记录本卡当前回放的 `C2/B79` 高字节、`C1/B24..B28`（`tpc_reconfig`）、以及 8 行硬行（`rows 2/3, 6/7, 22/23, 48/49`）现值。

---

## 六、步骤 2：逐卡推导「一窗大满贯」熔丝计划（严禁抄卡！）

GA100 熔丝由 **FF 覆盖池（`rows 222..486`，后者覆盖前者）** 与 **硬行列熔丝（只能 0→1 单向置位）** 组成。老手可按安全序**一窗烧完 ~32 行（约 24 行 FF + 8 行硬行增量）**；新手也可用 CiMP v2.2.0 分两批烧（Pass 1 绿区 SM/80G/Gen4 冷启验真 → Pass 2 黄红区媒体/限速/硬行/DEVID），风险隔离度更高。

### 1. 每张卡必须独立推导的 6 处关键差异（绝对不能抄别人的值）

| 必变项 | 为什么不能抄？ | 正确推导方式 |
|---|---|---|
| **FF 池起始行号** | 出厂已用行数每张卡不同（如 `row 295` vs `row 328`） | 从本卡 `cold1.json` 找末条非空行 `+ 1` |
| **坏块掩码（TPC / FBP 等）** | 每张卡物理坏块位置不同（126 SM / 124 SM 等） | `*_DISABLE` 严格对齐本卡 `*_DEFECTIVE`，绝不强开物理坏块 |
| **`SYS_PIPE_DISABLE`（GPC0 防砖！）** | 若遇到 **`GPC 0` 物理缺陷的卡**，把 `GPC_DISABLE` OR 进去会关掉主 `SYS_PIPE 0`，直接卡死在 `GFW 0x01`！ | **严格直接取 `OPT_SYS_PIPE_DEFECTIVE & 0xFF`，绝不 OR `GPC_DISABLE`！** |
| **`TPC_RECONFIG` 块号** | 8 个 GPC 跨越 `C1/B24..B28`，不同卡非零位落点不同（如卡 1 仅在 `C1/B26`，卡 2 在 `C1/B26 + C1/B27`） | 逐 GPC 检查 `OPT_TPC_GPC0..7_RECONFIG`，按本卡实际非零字节动态清零（注意保留 `C1/B24[7:0]` / `C1/B28[15:8]` 等非 RECONFIG 位） |
| **`C2/B79` 高 8 位** | 每张卡工厂保留高字节不同（实测见过 `0x9a`、`0x1c`、`0x2e`） | 公式：`((old_b79 & 0xFF00) << 16) \| (79 << 6) \| 2`，**只清低 8 位限速位，保留本卡高 8 位！** |
| **硬行 `rows 22/23` 原值** | 不同批次原值不同（如 `0x00000010` vs `0x00800000`） | 硬行**只写增量 delta（`0x00080000`）**，严禁写全字！ |

### 2. 四段「前缀安全序」编排结构（一窗大满贯参考）

| 阶段 | 行数 | 烧录内容 | 安全设计目的 |
|---|---:|---|---|
| **段 1 · 金丝雀** | 1 行 FF | `C2/B39`（清 `bit 9`，保留原其余位含 `bit 1`；常见原值 `0x0782 → 0x0582`，即 `0x058209c2`） | 活体检验本窗 VPP 与写/回读通路；异常立即止损，零硬行风险 |
| **段 2 · 全套 FF 解锁** | ~21 行 FF | ① **80 GiB 显存**：`C1/B5, B6, B7, B19, B20`（对齐本卡 `FBP/FBPA/FBIO/ROP_L2` 坏块）；<br>② **满血 SM + 5×NVDEC**：`C1/B8`（合并 5×NVDEC）+ `C1/B11..B17`（对齐本卡坏 TPC/PES）；<br>③ **PCIe Gen4**：按本卡原值清对应屏蔽位——`C2/B47`（常见 `0x0059 → 0x0051`，即 `0x00510bc2`）、`C2/B49`（常见 `0x00e4 → 0x0024`，即 `0x00240c42`）；<br>④ **媒体 / MIG / NVLink**：`C1/B9`（常见 `0x0004 → 0x0000`，即 `0x00000241`）、`C1/B23`（按 `OPT_SYS_PIPE_DEFECTIVE` 计算，严防误关 `SYS_PIPE 0`；全完好时为 `0x000005c1`）；<br>⑤ **RECONFIG 清零**：按本卡 `C1/B24..B28` 实际非零字节动态清零（如 `C1/B26` / `C1/B27`）；<br>⑥ **全精度算力解锁**：`C2/B78 (0x00001382)` + **`C2/B79`（保留本卡高字节清低字节）** | 全部在可覆写 FF 池内，共享块合并写入省 OTP 行 |
| **段 3 · 8 行硬行增量** | 4 对（8 行） | 全部严格只写 delta，且烧前断言 `(cur & delta) == 0` 并过 RIR 双布局校验：<br>① **`rows 6/7`**：核心必烧 `bit 27`（FP64 满速）+ `bit 28`（`OPT_ECC_EN`，**严禁碰 bit 29 `ECC_EN_CONTROL`!**），可选 `bit 18`（OpenGL，合并 delta `0x18040000`）；<br>② **`rows 48/49`**：delta `0x00000020`（`OPT_ROW_REMAPPER_EN`）；<br>③ **`rows 22/23`** *(vGPU / SR-IOV 必选，纯算力可选)*：delta `0x00080000`（`OPT_VGX_EN`）；<br>④ **`rows 2/3`** *(可选)*：delta `0x00200000`（TTU / poison） | 不可逆位放在中后段，确保 VPP 与通路已被前 22 行充分证实 |
| **段 4 · 身份改标压轴** | 最后 2 行 FF | `C2/B37 = 0x416a0942`（`DEVIDA → 0x20B5`）<br>`C2/B38 = 0x416a0982`（`DEVIDB → 0x20B5`）<br>*(注：以上两条均为本教程两张实卡同窗烧成验证的稳定值，与 `cmp170hx-ffcalc --a100` 一致；社区 CiMP v2.2.0 另有针对 SR-IOV VF 将 `DEVIDB` 设为 `0x20F5 / 0x41ea0982` 或不烧 `DEVIDB` 的方案，本教程两卡未实测 `0x20F5`)* | **强制放最后两行**：万一前段中止，卡仍保持原厂 `20c2` 可正常启动；`DEVIDA` 与 `DEVIDB` 同一窗口成对烧完，避免双 ID 不一致 |

> **绝对硬件红线**：
> 1. **严禁触碰 `row 0 / row 1`**；
> 2. **严禁碰 `rows 6/7 bit 29`（`ECC_EN_CONTROL`）**，置 1 会永久锁死硬件 ECC；
> 3. **严禁对硬行写入完整目标字**（必须严格写 0→1 增量 `delta`）；
> 4. 生成 `plan.json` 后，务必离线跑通 `cmp170hx-ffcalc` / `fuseplan` 回放校验与 `--self-test cold1.json`（全项 PASS）才能开窗！

---

## 七、步骤 3：三维猎窗提速实战心法（几小时缩到几分钟）

### 1. 金窗唯一合法判据（缺一不可）
```text
FUSECTRL = 0xe0040000
DSOV     = 0
CRC      = 0x55
PRIV_MASK (PLM) = 0xFFFFFFFF
```
> 若出现 `PLM = 0xfffffefe` 或 `CRC != 0x55` 属于 near-miss，**绝不能在非全满窗口下烧熔丝**，继续微调邻域直到三项全满并自动 `--hold` 持窗。

### 2. 两种高效猎窗路线（附开打前 1 秒探针自检）
- **开打前必做 · 1 秒无损 `PEX_RST` 接触自检**：接好 `PEX_RST` 探针上电后，先 `sudo setpci -s <BDF> COMMAND=0x0002`，然后用 `750 mV` 安全电压发一发无毛刺复位（`g 750 -40 750 -20 0 1 0 1 100 150 0 0`），立刻再读 `setpci -s <BDF> COMMAND`：
  - 若掉回 **`0x0000`** → 同时证明 **I2C 控压 + `PEX_RST` 探针导通**，可以放心开打；
  - 若仍为 **`0x0002`** → 探针虚接或氧化没接触到焊盘，重顶探针再试，切勿盲打浪费时间。
- **多卡同台架甜点高度收敛**：同一套 Pico 2 `push3` 台架上，同批 CMP 170HX 的黄金窗口非常接近（实测 4 卡中两张 108 SM 直接共用 `365 -40 750 -20 0 1 0 1 115 150 0 0` 一发命中，126 SM 仅微调到 `353 mV / 120` 1–2 发即中）；从第二张卡起可直接从前卡甜点邻域小步微调，无需每次从头大范围盲扫。
- **路线 A · 三维搜索序列（无 NVVDD 采样线也可直接跑）**：`train → readmap → init → slow → overlap`
  1. 每张卡 VRM 实际下欠差异可达 **35–60 mV**，且 `v_dip` 是离散的（**6.25 mV 一档**），别死磕一维电压盲扫；
  2. 先做 `train` 摸清当前卡的压降边界（可能呈非单调形态：`lost → stall(SENT=0) → stall(CRC坏块) → under → lost`）；
  3. `readmap` 阶段只要看到不同 `s1` 切到不同 CRC 坏块，即说明毛刺已精准落在熔丝读取窗口上，不必耗时精绘；
  4. 真正决定 `DSOV=0` 突破的是 **`init`（如 `s1 = -47..-97`）** 与 **`slow` / 三维 `overlap` 邻域加密**；当 `init` 某档全程 `SENT=0` 无 poison（偏浅 1 档），立刻下移 1 档打 `init`，实测往往寥寥数发直接命中金窗！
- **路线 B · CiMP v2.2.0 分析式谷值猎手（`--mode trough`）**：
  - 临时用 debug 固件 + NVVDD 采样线跑 2 发浅试探测出单卡真实下欠偏移 `d_card = trough_mv - v_cmd`，随后撤掉采样线直接瞄准硅片目标谷值 `334 → 309 mV` 推进，同样极快。

### 3. 三个极易拖慢进度的隐形坑
- **温度门限（`tmin_c`）坑**：VRM 温度传感器开机空载稳态通常在 `38–40 °C`。如果把下限设在 `40.0 °C` 以上，每次重启都要白等 5–10 分钟不开火 → 下调至 **`37.0–46.0 °C`** 即可开机即打。
- **`STALLRUN` 过小坑**：连续 `stall` 触发强制重启的阈值太小（如 `8`）会频繁浪费重启时间；测绘期放宽到 `32–36` 可单次启动扫完整列。
- **VRM Profile 污染陷阱（`0xB9 = 0x0001`）**：某次 `lost` 掉线后若 VRM 未完成 profile 恢复，寄存器 `0xB9` 会残留在 fast 态 `0x0001`（原厂约 `0x0039`），之后固件会 100% 拒绝发射（全 `ABORT / nack`）。遇到 `lost` 后查 `0xBA/0xB9/0x30/0x31/0x32/0x45`，一旦污染只需 **BMC 断电停 20–30 秒再上电**即可复原（不需拔市电）。

---

## 八、步骤 4：窗内干跑 + 一窗烧录 + 断电撤针

金窗命中并 `--hold` 后，**严禁发任何 `r` / `PEX_RST` / `park` / `FLR` 复位指令**（任何复位都会瞬间丢窗！）。

1. **窗内只读预检（不加 `--commit`）**：使用本仓库自带的硬行列 + FF 安全烧写脚本 [scripts/burn_col_ff.py](scripts/burn_col_ff.py)（计划格式见 [scripts/plan-col-ff.example.json](scripts/plan-col-ff.example.json)），在离线跑通 `--self-test` 后，窗内先不加 `--commit` 做只读预检，核对所有计划行现状值与本卡 `cold1.json` 逐字一致、RIR 双布局全过、硬行白名单与 `bit 29` 封禁全过：
   ```bash
   # 离线静态核验（无需硬件，开窗前必跑）
   python3 scripts/burn_col_ff.py --plan plan.json --self-test cold1.json

   # 金窗 --hold 后只读 dry-run（需指向 dalzyu/pico-ga100vfi 的 host 目录）
   sudo python3 scripts/burn_col_ff.py \
     --host-dir /path/to/pico-ga100vfi/host \
     --bdf <BDF> --plan plan.json
   ```
2. **正式提交烧录**：
   ```bash
   sudo python3 scripts/burn_col_ff.py \
     --host-dir /path/to/pico-ga100vfi/host \
     --bdf <BDF> --plan plan.json \
     --commit --before cold1.json --save-after after-all.json
   ```
   - 该脚本内置**严格数组保序（金丝雀优先、身份压轴）**、**强制显式 `baseline_row0`**、**硬行白名单 `{2,3,6,7,22,23,48,49}`**、**封禁 `row 0/1` 与 `rows 6/7 bit 29 (ECC_EN_CONTROL)`**、**硬行强制只写 `delta` + RIR 双布局校验**、**9 项 arming 断言**、**每行写前/写后门控复核**及 **`0..487` 全场 diff 校验**（`rows 488..507` 属于 IFF 易失区，金窗态与冷态不同属正常）。
   - ⚠️ **已知旧脚本误报避坑**：部分早期脚本用 `(val >> 24) == 0xBA` 判读毒态；若某张卡出厂某行原值恰好以 `0xBA` 开头（如 `0xbafec424`），会在收尾导出时误报 poison。本仓库 [scripts/burn_col_ff.py](scripts/burn_col_ff.py) 已修复为精准匹配 PRI 错误前缀 `0xBADFxxxx / 0xBAD0xxxx` 并复核 `FUSECTRL/DSOV`；若使用其他旧脚本遇到此误报，**切勿惊慌或重复烧写**，对照 `cold1.json` 核验该行原值并确认 `FUSECTRL=0xe0040000 / CRC=0x55 / DSOV=0` 即可。
3. **烧完后立刻备份 `after-all.json` 并撤针**：
   - 因最后两行已改标 `20b5`，**跳过 `park` 脚本**；
   - 直接 `sudo systemctl poweroff` → **彻底断市电 ≥ 60 秒**；
   - **在彻底断电状态下**，按 **`PEX_RST → SDA/SCL → GND`** 拆干净所有探针（此后这张卡不再需要任何飞线！）。

---

## 九、步骤 5：冷启跨刷官方 A100 80GB VBIOS

1. **首次冷启（务必耐心等待长 POST！）**：
   - 上电开机后，由于卡片现在自报 `10de:20b5` 且请求 **128 GB BAR1**，主板 BIOS 需要重排 MMIO 地址空间，**首次 POST 耗时 3–5 分钟属完全正常现象，切勿以为死机而强断电！**
   - 进系统后核验：`lspci -nn | grep 10de` 显示 **`10de:20b5`**，`lspci -vv -s <BDF>` 显示 **`Region 1 ... [size=128G]`**，且无 `nvidia` 驱动加载。
2. **跨刷官方 A100 80GB VBIOS（纯 Linux 官方 `nvflash 5.867` 一站式推荐）**：
   - 因熔丝已把 PCI Device ID 永久烧为 `10de:20b5`，`-6` 仅需跳过 Subsystem ID（`1533`）校验——实测在 **纯 Linux 无驱动维护态直接用官方 `nvflash 5.867`** 即可一站式完成 InfoROM 0-diff 修补与官方 A100 VBIOS 跨刷，**彻底告别 Windows 双系统与 `nvflashk`**：
   ```bash
   # 推荐：Linux 官方 nvflash 5.867（与步骤 6 同一工具，零 Windows 依赖）
   sudo /opt/nvflash-5.867/x64/nvflash --protectoff
   sudo /opt/nvflash-5.867/x64/nvflash -i0 -6 A100_80GB_PCIe_P1001_SKU230_92.00.A0.00.03_full_spi.rom

   # 备选：使用 nvflashk
   # sudo ./nvflashk --protectoff
   # sudo ./nvflashk -i0 -6 A100_80GB_PCIe_P1001_SKU230_92.00.A0.00.03_full_spi.rom
   ```
   - ⚠️ **确认提示读取 `/dev/tty`，管道 `yes |` 无效**：务必在交互终端（如 `ssh -t`）肉眼核对屏幕打印 **`92.00.6D.00.0A (20C2) → 92.00.A0.00.03 (20B5:1533)`** 后再手动按 `y`。
   - 等待进度 100% 提示 `A reboot is required for the update to take effect.`。
3. **彻底断市电 ≥ 60 秒冷启**：刷新 FSP 能力锁存，确保卡片正式以 `10de:20b5:10de:1533` + `128G BAR1` + `Gen4 x16` 枚举。

---

## 十、步骤 6：纯软件免拆机修补 InfoROM（解锁全栈原生 ECC + Row Remapper）

> **最后一块拼图！零拆卡、零编程器、只写 InfoROM 区（完全不动 VBIOS）。**
> 建议趁主机仍处于无驱动维护态（刚刷完 A100 VBIOS 冷启后，且将 `pci-stub.ids` 临时改为 `10de:20b5`）直接一气呵成做完！

### 1. 为什么必须补这一步？
- 跨刷 A100 VBIOS 不会覆盖 InfoROM 区；出厂 CMP InfoROM 缺少 `EEN` 与 `ECC` 两个对象，且 `IMG` 里的 PCI ID 仍是 `0x20C2`；
- 不补的话，`nvidia-smi` 的 ECC 模式和全部 SRAM/DRAM 计数器都会报 `N/A`；
- 补齐 `IMG(20C2 → 20B5) + EEN(enabled) + ECC` 后，纯官方开源驱动会原生识别并全栈开启 **HBM2e DRAM + L2 高速缓存 + SM/片上 SRAM 硬件 ECC** 与 **Hardware Row Remapper**。

### 2. 纯净环境防坑检查（非常重要！）
`nvflash 5.867` 执行 `--save / --flashinforom` 时有两道严格检查：
1. **不能在曾经加载过 `nvidia-open`（GSP 已启动）的当前开机周期里 `rmmod` 后直接刷**（会报 `A system restart might be required`）——必须冷启进入**从未加载过 `nvidia` 的无驱动维护态**；
2. **宿主机如果有会定时调用 `nvidia-smi` / `pynvml` 的监控或风扇脚本，必须先停掉**，否则它们或 `systemd-udevd` 会自动建出 `/dev/nvidiactl`，导致 `nvflash` 误判驱动仍在载而拒绝执行！
   ```bash
   # 确认零 nvidia 模块，必要时临时停掉 GPU 监控服务与 udevd 并清理残留设备节点
   lsmod | grep -i nvidia                  # 必须为空
   sudo rm -f /dev/nvidiactl /dev/nvidia*  # 若被监控或 udev 重建，先停监控/udevd 再删
   sudo setpci -s <BDF> COMMAND=0x0002     # 确保内存解码开启
   ```

### 3. 备份 → 干跑 → 刷写 → 逐字节回读校验
使用 `cmp170hx-8gb-vfi-tools` 中的 `tools/cimp/cimp_a100.py`（或 `a100-unlock-lite` PR #2 的 `patch_inforom.py`）配合官方 `nvflash`：

```bash
# ① 先跑 --dry-run（只备份原厂 .ifr 并离线计算补丁，绝不写入 SPI！）
sudo python3 cimp_a100.py patch-inforom \
  --bdf <BDF> \
  --nvflash ./nvflash \
  --backup-dir ./inforom-backups \
  --enable-ecc \
  --dry-run

# ② 检查干跑结果：原厂约 43 KB / 15 对象（RRL=present, EEN=missing, ECC=missing）
#    修补后约 63 KB / 17 对象（原有 15 对象逐字节保留 + IMG->0x20b5 + EEN=enabled + ECC=present）
#    ⚠️ 强烈建议先把 original.ifr 拷到异机妥善归档！

# ③ 正式刷写 InfoROM 并自动执行新鲜回读校验（去掉 --dry-run）
sudo python3 cimp_a100.py patch-inforom \
  --bdf <BDF> \
  --nvflash ./nvflash \
  --backup-dir ./inforom-backups \
  --enable-ecc
```

- 验收判据：日志打印 `InfoROM image updated successfully.`，且重新 `--save readback.ifr` 与 `patched.ifr` 的 **17/17 对象及整文件 SHA-256 逐字节完全一致（`0 diffs`）**。
- **完成后务必再彻底断电冷启（关机停 30–60 秒再上电）**，让 FWSEC 与硬件 ECC 控制器从新 InfoROM 冷启动！

---

## 十一、步骤 7：恢复纯官方开源驱动 + 6 项毕业验收

### 1. 清理维护态并安装纯官方驱动
1. 删除维护态驱动黑名单并从 `/etc/default/grub` 移除 `pci-stub.ids=...`（若历史装过 `gpu-unlock` / `cmpunlocker` 等第三方补丁务必彻底卸载）：
   ```bash
   sudo rm -f /etc/modprobe.d/blacklist-nvidia-vfi.conf
   # 编辑 /etc/default/grub 移除 pci-stub.ids=...
   sudo update-grub && sudo update-initramfs -u -k all
   ```
2. 推荐使用发行版官方原版 **`nvidia-driver-615-open` / `nvidia-driver-620-open`**（开源内核模块原生完美识别 `10de:20b5`，且自带下一节降压超频所需的 `romOverride` 能力）。
3. 冷启进入系统，开启持久模式：
   ```bash
   sudo nvidia-smi -pm 1
   ```
   > 若宿主机用 Docker/Podman 跑容器推理，驱动升级后记得刷新 CDI 配置：`sudo nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml`。

### 2. 六项终极毕业验收标准

| 验收项 | 检查方式 | 合格判据（实测参考） |
|---|---|---|
| **① 基本面与链路** | `nvidia-smi`、`lspci -vv -s <BDF>` | `NVIDIA A100 80GB PCIe` / **`81920 MiB`** / `300 W` / VBIOS `92.00.a0.00.03` / **`16GT/s x16 (Gen4 x16)`** / `128G BAR1` |
| **② MIG 与媒体引擎** | `nvidia-smi mig -lgip`、CUVID 探测 | `1g.10gb` 显示 `8/8 free`；`5×NVDEC + 1×NVJPG + OFA` 正常可用 |
| **③ 全栈硬件 ECC 与 Row Remapper** | `nvidia-smi -q -d ECC`<br>+ `nvidia-smi -q \| grep -A 15 "Remapped Rows"`<br>+ BAR0 只读寄存器核查 | `ECC Mode`: **`Current Enabled / Pending Enabled`**；Volatile/Aggregate **SRAM（L2/SM/uC/PCIe/Other）与 DRAM 计数全为 `0`**；`Remapped Rows: Max 640 bank(s)`。<br>BAR0 硬件铁证：`0x823814` bit15（L2/LTC ECC）= `1` & bit16（DRAM ECC）= `1`；`0x9a0084` / `0x17e318` / `0x17e21c`（L2 三寄存器）bit0 全 `1`；20 个活分区 `FBPA ECC_CTRL = 0x41` |
| **④ 全精度 CUDA 算力** | PyTorch 8192² GEMM（用 `torch.cuda.Event` 计纯 GPU 时间） | 124 SM 实测参考：FP64 ~18.5 / FP32 ~20.6 / TF32 ~114 / BF16 ~242 / FP16 ~228 TFLOPS / INT8 ~383 TOPS |
| **⑤ 显存深度拷机** | 76 GiB 全图形显存读写测试（`ctypes` 调 `libcuda` 务必声明 `argtypes`） | **0 错块**，HBM2e 写入实测 **~1715–1725 GB/s**，拷机后 `nvidia-smi` ECC 计数保持 `0` |
| **⑥ 温控与稳定性** | `dmesg \| grep -iE "Xid\|AER\|NVRM"` | 全程 **0 Xid / 0 AER**，满载建议控温 GPU/HBM ≤ 70 °C |

---

## 十二、进阶玩法：纯官方开源驱动内存级降压超频（`romOverride`）

刷成 A100 80GB 后，原厂功耗墙为 300 W，高负载下经常撞功耗墙降频。使用官方 **615/620+ 开源驱动** 自带的 `NVreg_RegistryBinaryFilePerDevice` 内核参数（结合 [`Zagitta/gpu-unlock`](https://github.com/Zagitta/gpu-unlock) 的 `vbios.c` 离线生成的微型 `romOverride` 补丁），可以在**不改驱动代码、不刷 SPI 芯片**的前提下，纯内存级覆盖 VBIOS 频压策略表：

- 解锁 NVML 核心 VF 偏移（`-1000 ~ +1000 MHz`）
- 功耗墙可调范围扩展至 `100–300 W`
- 启用空闲 `P8` 节能态（待机仅 **~41 W / 35 °C**，210 MHz）
- **零风险**：删掉一个 `.conf` 重启即 100% 恢复原厂态

### 落地步骤（配套脚本见本仓库 `scripts/`）
1. 在本地使用 `gpu-unlock` 的 `vbios.c` 针对你自己的 `92.00.A0.00.03` VBIOS 离线生成 6 个微型二进制覆盖补丁 `ovr_00.bin ~ ovr_05.bin`（共约 140 字节，内置版本号防呆校验），放入 `/lib/firmware/nvidia/a100-overrides/`。
2. 复制 [scripts/a100-overrides.conf.example](scripts/a100-overrides.conf.example) 为 `/etc/modprobe.d/a100-overrides.conf` 并替换为本机实际 PCIe BDF。
3. **关键避坑（把 `.bin` 打进 `initramfs`）**：Ubuntu/Debian 默认在 `initramfs` 阶段就早载了 `nvidia` 模块，若不把 `/lib/firmware/nvidia/a100-overrides/*.bin` 打包进 `initrd`，启动日志会报 `rc=-2`（找不到固件文件）导致覆盖失效。将 [scripts/initramfs-hook-a100-overrides.example](scripts/initramfs-hook-a100-overrides.example) 放到 `/etc/initramfs-tools/hooks/a100-overrides`、`chmod +x` 并执行 `sudo update-initramfs -u -k all`（用 `lsinitramfs` 确认 `.bin` 已进镜像）。
4. 重启后即可使用本仓库自带的零依赖脚本 [scripts/set_uv.py](scripts/set_uv.py) 与 [scripts/a100-undervolt.service](scripts/a100-undervolt.service) 一键生效或开机自启。

### 实测降压超频收益参考（124 SM 实卡，8192² GEMM，全程校验和 0 误差 / 0 Xid）

| 档位设置 | BF16 TFLOPS | FP32 TFLOPS（均值频 / 功耗） | FP64 TFLOPS（均值频） | 点评 |
|---|---:|---|---|---|
| 300 W / `+0 MHz`（原厂） | 241.6 | 20.57（1350 MHz / ~297 W） | 18.29（1196 MHz） | 原厂基准 |
| **250 W / `+120 MHz`（低温高能效推荐）** | 208.0 | **20.51（1347 MHz / 252 W）** | 17.86（1136 MHz） | **FP32 追平原厂 300 W，直省 50 W！** 跑大模型推理全程稳锁 1410 MHz |
| **300 W / `+120 MHz`（全能甜点）** | 243.7 | **21.45（1410 MHz 满频）** | 19.02（1253 MHz） | 性能拉满且留足安全余量 |
| **定频 1260 MHz / `+120 MHz`** | 242.8 | 19.17（1260 MHz / **211 W**） | 19.00（1250 MHz） | 比同频 0 偏移（248 W）**直省 37 W（-15%）** |
| 300 W / `+180 ~ +210 MHz`（上限摸底） | **248.4** | **21.45（1410 MHz / 249 W）** | **19.73（1306 MHz）** | FP64 直接反超市售 108 SM A100（19.5 TFLOPS），单卡体质而异需严格烤机验真 |

---

## 十三、选配对比：硬解完还需要装 `a100-unlock-lite` 软解模块吗？

社区还有一个较火的项目 [`sczhengyabin/a100-unlock-lite`](https://github.com/sczhengyabin/a100-unlock-lite)（Linux DKMS 内核模块），注意区分定位以免混淆：
- **它不能替代电击硬解**：它只支持**已经刷成 `10de:20b5` 的 A100 卡**，每次开机在 `nvidia` 驱动加载前用 SEC2 易失性重写寄存器。
- **按本文做完全熔丝硬解 + InfoROM + 官方驱动 `romOverride` 后，单卡日常完全不需要装它**：它的 `fma`（FP64/全速）、`sm_reconfig`（最后 4 SM）、`ecc` 三项我们已经全部永久硬解闭环，零第三方内核模块更稳。
- **仅在以下两种进阶需求下才考虑按需启用它**（且关闭与硬解重叠的 `fma/sm_reconfig/ecc`）：
  1. **多卡同机跑张量并行需要 PCIe P2P（`p2p=on`）**：`NV_P2P` 无熔丝 undo 位，可借其开机 trap 30 拦截 `0x821030` 返回 `0`（还需搭配支持 BAR1 P2P 的开源驱动，且双卡须插在**同一颗 CPU Root Complex** 下，跨路易 kernel panic）；
  2. **极限探索 HBM2e 显存超频（`mclk`）**：支持运行期通过 `FB stop` + HBM PLL NDIV 将显存从 1512 MHz 尝试超至 1620–1728 MHz（实测长稳风险高于核心降压，且开启了本文 §十 的原生 ECC 计数后，超频一旦出现任何 CE 报错即可第一时间察觉）。

> **本 Fork 实测扩展（多卡混插 + 1728 MHz 满血 HBM + EPYC 防漂移）**：详见 [docs/MULTI_GPU_AND_1728MHZ.md](docs/MULTI_GPU_AND_1728MHZ.md) —— 涵盖 **1×改制 A100 + 3×CMP 170HX 混插 12/12 全双向 Mailbox P2P**（[`luannanxian/cmpunlocker`](https://github.com/luannanxian/cmpunlocker)）、**可逆 `1728 MHz` HBM2e 提频（实测 `1941.5 GB/s`，74 GiB 压测 0 错 / 0 ECC）**、离线 [`scripts/gen_ovr.c`](scripts/gen_ovr.c) 生成器、EPYC 防总线漂移多 BDF 配置与 `--pci auto` 防误触降压，以及配套 Pico 2 烧录固件与自动化熔丝计算器（[`luannanxian/cmp170hx-pico2-kit`](https://github.com/luannanxian/cmp170hx-pico2-kit)）。

---

## 十四、高频踩坑速查表（血泪总结）

1. **接拆线/刷 Pico 不断电或不拆 GP22** → 1.8V `PEX_RST` 倒灌或按死复位；**严守两段式接线 + `p` 命令必验 `ie=0/oe=0/out=0`**。
2. **裸发 `r` 复位验证后直接开打** → 卡留在半初始化态（BAR0 全 `0xffffffff`），误报 poisoned；**验证完必断市电 ≥ 60 秒冷启**。
3. **跨卡抄 `plan.json`** → `C2/B79` 高字节、坏块掩码、`TPC_RECONFIG`、FF 起始行、硬行 `rows 22/23` 每张卡都不同，抄了必翻车。
4. **`GPC 0` 坏块卡误把 `GPC_DISABLE` OR 进 `SYS_PIPE_DISABLE`** → 关掉主 `SYS_PIPE 0` 卡死 `GFW 0x01`；务必直接取 `OPT_SYS_PIPE_DEFECTIVE & 0xFF`。
5. **改完 `DEVID` 才想起没备份原厂 ROM** → 来不及；**必须在 `20c2` 状态下完成双备份**。
6. **在 `nvflashk` 用管道喂 `y`** → `nvflashk` 读 `/dev/tty` 会卡死；必须交互终端核对版本号后再按 `y`。
7. **首次 128G BAR1 开机黑屏 3 分钟以为砖了强断电** → 主板重排 128 GB MMIO 正常需要 **3–5 分钟**，耐心等待即可。
8. **刷完 VBIOS 或补完 InfoROM 只软重启不冷启** → FSP 锁存与 InfoROM/ECC 初始化未完整刷新；**每次刷完必断电冷启 ≥ 30–60 秒**。
9. **补刷 InfoROM 时 `nvflash` 反复报 `rmmod nvidia` 或 `system restart required`** → ① 不能在 `nvidia-open` 跑过 GSP 后热卸载直刷，必须冷启进无驱动维护态；② 停掉后台轮询 `nvidia-smi/pynvml` 的监控服务（必要时暂停 `systemd-udevd`）并删掉 `/dev/nvidiactl`。
10. **猎窗期多次 `lost` 后突然 100% ABORT** → VRM 寄存器 `0xB9` 停在 `0x0001`；BMC 断电 20–30 秒即可恢复。
11. **算力压测循环内高频调 `nvidia-smi`** → 进程开销会把 BF16 实测值拉低一半以上，务必用 `torch.cuda.Event` 纯 GPU 计时。
12. **旧版 `gpu-unlock` 驱动残留** → 改标 `20b5` 后不要再加载任何旧解锁补丁，彻底卸载后走纯官方驱动最稳。
13. **EPYC 主板跨重启交换相邻槽位 PCIe 总线号（如 `41:00.0 ↔ 42:00.0`）** → 单 BDF 的 `romOverride` 与硬编码 `--pci` 降压脚本会偶发失效；可在 `a100-overrides.conf` 用分号连续列出候选 BDF（依靠 `.bin` 内 5 字节版本号防呆），`set_uv.py` 使用 `--pci auto` 按 `10de:20b5` 自动定位。
14. **使用 `nvflash-5.833` 刷完 InfoROM 后提示 `ROM` 对象有 2 字节差异** → `nvflash` 写入成功时会自动在 `ROM` 头更新当日刷新日期（2 字节），属正常现象；使用 **`nvflash-5.867`** 可做到严格 `0-diff` SHA-256 回读。
15. **多卡配置 `NVreg_RegistryBinaryFilePerDevice` 报错 `string parameter too long`** → Linux 内核 `module_param_string` 限制整串 ≤ **1024 字节**；多卡（尤其 EPYC 6 个候选 BDF）务必把 `ovr_00..05.bin` 放到短路径 `/lib/firmware/nvidia/a/0..5`（6 个 BDF 仅 ~750 字节），详见 [docs/MULTI_GPU_AND_1728MHZ.md](docs/MULTI_GPU_AND_1728MHZ.md)。
16. **多卡连刷拿错卡 / CH341A 外刷防砖注意点** → 每次插卡、刷 ROM 或夹子外刷前，**必须先核对板卡 `SN / UUID`**（外刷前先读 `chip_before.bin` 搜序列号）；CMP 170HX 板载 SPI Flash 为 **`W25Q80EWSNIG`（1.8V 25 系列）**，CH341A 必须配 **1.8V 转换座** 并插在 **25 系列 1 号脚位**，严禁 3.3V 直连。

---

## 十五、引用与致谢（References & Credits）

本教程及完整实战闭环高度建立在开源硬件社区众多先行者的逆向工程、工具开发与实卡验证基础之上，特此向以下项目与贡献者致以诚挚感谢（按技术链路排序）：

| 项目 / 资料 | 作者 / 维护者 | 本教程所引用或借鉴的核心贡献 |
|---|---|---|
| [`dalzyu/pico-ga100vfi`](https://github.com/dalzyu/pico-ga100vfi) | `dalzyu` | RP2350 GA100 电压毛刺注入（VFI）固件与主机控制套件的奠基项目 |
| [`darkmaniac7/cmp170hx-8gb-vfi-tools`](https://github.com/darkmaniac7/cmp170hx-8gb-vfi-tools) | Isaac Maple (`darkmaniac7`) | CiMP v2.2.0 一站式台架套件、`push2/push3` 固件补丁、三维/谷值猎窗（`SWEET_SPOT` / `OVERLAP_EDGE` / `trough_hunter`）、`GPC 0` `SYS_PIPE` 防砖规则、离线熔丝规划器及 `cimp a100` 转换与 InfoROM 工具链 |
| [Allspark: CMP 170HX to A100 unlock guide](https://cmp.wiki/wiki/Allspark:_CMP_170HX_to_A100_unlock_guide) & [cmp.wiki](https://cmp.wiki/) | Petri Krohn 及 cmp.wiki 社区 | GA100 熔丝架构、FF 与硬行列熔丝烧录规则、A100 VBIOS 跨刷、ECC / MIG / vGPU / SR-IOV / P2P 硬件边界的权威参考 |
| [`sayhellotojungle/cmp170hx-ffcalc`](https://github.com/sayhellotojungle/cmp170hx-ffcalc) | `sayhellotojungle` | GA100 熔丝链位图定义、FF 记录编解码与离线回放模拟器 |
| [`repeaterdroid/cmp170hx-mig-nvdec-nvjpg-ofa-unlock`](https://github.com/repeaterdroid/cmp170hx-mig-nvdec-nvjpg-ofa-unlock) | `repeaterdroid` | MIG（`SYS_PIPE`）、5×NVDEC、NVJPG 与 OFA 熔丝位逆向与功能实测验证 |
| [`y0usaf/nvflashk-linux`](https://github.com/y0usaf/nvflashk-linux) | `y0usaf` | 可审计的 Linux NVFlash 跨 PCI ID 刷写补丁工具 |
| [`Zagitta/gpu-unlock`](https://github.com/Zagitta/gpu-unlock) | `Zagitta` | `romOverride` 内存级 VBIOS 覆盖表生成逻辑（`vbios.c`）与 `gpu-unlock 3.0` 纯软件 InfoROM 修补工具 `patch_inforom.py` 的原始来源 |
| [`sczhengyabin/a100-unlock-lite`](https://github.com/sczhengyabin/a100-unlock-lite) & [`PR #2`](https://github.com/sczhengyabin/a100-unlock-lite/pull/2) | `sczhengyabin`、`fouvy` | 已转 A100 卡的软解模块架构参考（PCIe P2P trap 30 / HBM 显存超频）、详尽的 BAR0 ECC 寄存器位定义文档及 10 卡实测的 InfoROM `IMG/EEN/ECC` 修补验证 |
| [`NVIDIA/open-gpu-kernel-modules`](https://github.com/NVIDIA/open-gpu-kernel-modules) | NVIDIA & 开源社区（含 `aikitoria` BAR1 P2P 分支） | 官方开源内核驱动对 A100 80GB PCIe 的原生支持与 `NVreg_RegistryBinaryFilePerDevice` 内存级覆盖接口 |

> 若本教程遗漏了任何相关开源项目或贡献者，欢迎提交 Issue / PR 补充修正！
>
> **AI 辅助创作声明与致谢**：本仓库的教程梳理、结构编排、命令核验与辅助脚本编写过程均借助 AI 编程助手协作完成，文中全部关键硬件参数、寄存器读数与性能实测数据均已在真实硬件平台上完成验证；特此诚实披露并向 AI 助手的协作支持致谢。

---

## 十六、免责声明（Disclaimer）

> **⚠️ 重要提示：操作前请务必完整阅读本声明**
>
> 1. **高风险不可逆硬件操作**：本仓库记录的方法涉及 **1.8V 硬件飞线、VRM 电压毛刺注入（VFI）、GPU OTP 熔丝永久性烧录、跨 PCI ID 刷写 VBIOS、修补 InfoROM 及核心频压偏移调节**。任何接线失误、参数误配、断电中断、芯片个体差异或跨卡照抄均可能导致**显卡永久变砖、主板/电源/外设烧毁或人员安全风险**。
> 2. **仅供个人技术学习与研究**：本文档与配套脚本仅作个人硬件原理研究与社区经验交流之用，**不构成任何商业建议或操作承诺**。所有操作将导致设备失去原厂保修与官方技术支持。
> 3. **非官方与无隶属关系**：本项目为完全独立的社区技术整理，与 **NVIDIA Corporation** 或任何显卡/主板厂商均无任何关联、授权或背书关系；文中涉及的商标、产品名称归各自权利人所有。
> 4. **不分发专有软件与固件**：本仓库仅提供原创中文教程与辅助脚本，**不包含、不托管亦不分发**任何 NVIDIA 专有固件、VBIOS ROM、InfoROM 或闭源工具二进制文件；用户须自行确保所使用固件与工具的合法合规来源。
> 5. **按“现状”提供且风险自担**：本仓库全部内容均按 **“现状（AS IS）”** 提供，不附带任何明示或暗示的担保（包括但不限于准确性、完整性、稳定性或特定用途适用性）。作者与贡献者不对因参考、使用或误用本仓库任何内容而引发的直接或间接损失（包括但不限于硬件损毁、数据丢失、系统崩溃、业务中断或法律纠纷）承担任何责任。**继续阅读并照此操作即视为您已充分知悉全部风险并自愿承担一切后果。**
