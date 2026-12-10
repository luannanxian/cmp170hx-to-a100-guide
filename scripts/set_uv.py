#!/usr/bin/env python3
"""A100 80GB PCIe 轻量 NVML 降压偏移与功耗墙设置工具（纯 Python 标准库，零外部依赖）。

前置条件：
  官方开源驱动（615/620+）已通过 NVreg_RegistryBinaryFilePerDevice 内存级 romOverride
  解锁 GPC VF 频率偏移与功耗墙范围。

用法示例：
  # 混插环境推荐：仅对本机全部 10de:20b5（A100 80GB PCIe）生效，绝不误改 CMP 170HX 功耗墙
  sudo python3 set_uv.py --pci auto --offset 120 --pl 300

  # 单卡 / 纯 A100 多卡统一启用 250 W 低温高能效档（自动跳过未解锁 VF 偏移的卡）
  sudo python3 set_uv.py --all --offset 120 --pl 250

  # 指定 PCI BDF 或 GPU 索引
  sudo python3 set_uv.py --pci 0000:41:00.0 --offset 120 --pl 250
  sudo python3 set_uv.py --gpu 0 --offset 120 --pl 300

  # 恢复默认
  sudo python3 set_uv.py --pci auto --offset 0 --pl 300
"""
from __future__ import annotations

import argparse
import ctypes
import glob
import os
import subprocess
import sys


def find_a100_bdfs() -> list[str]:
    """Return sorted PCI BDFs for all 10de:20b5 (A100 80GB PCIe) devices."""
    bdfs: list[str] = []
    for dev_path in sorted(glob.glob("/sys/bus/pci/devices/*")):
        try:
            vendor = open(os.path.join(dev_path, "vendor")).read().strip().lower()
            device = open(os.path.join(dev_path, "device")).read().strip().lower()
        except OSError:
            continue
        if vendor == "0x10de" and device == "0x20b5":
            bdfs.append(os.path.basename(dev_path))
    return bdfs


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Set A100 80GB PCIe GPC VF clock offset and power limit via NVML."
    )
    ap.add_argument("--gpu", type=int, default=0, help="目标 GPU 索引（默认 0）")
    ap.add_argument("--all", action="store_true", help="对全部 GPU 生效（纯 A100 宿主机）")
    ap.add_argument(
        "--pci",
        default=None,
        help="按 PCI BDF 指定目标卡，或传 'auto' 仅自动匹配 10de:20b5（A100+170HX 混插强烈推荐）",
    )
    ap.add_argument("--offset", type=int, required=True, help="核心 VF 偏移 MHz（常规建议 0..150）")
    ap.add_argument("--pl", type=int, default=250, help="功耗墙 W（常见范围 100..300，默认 250）")
    args = ap.parse_args()

    pci_targets: list[str] = []
    if args.pci is not None:
        pci_targets = find_a100_bdfs() if args.pci == "auto" else [args.pci]
        if not pci_targets:
            print("ERROR: no 10de:20b5 GPU found", file=sys.stderr)
            return 1
        for bdf in pci_targets:
            subprocess.run(
                ["nvidia-smi", "-i", bdf, "-pm", "1"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
    else:
        subprocess.run(
            ["nvidia-smi", "-pm", "1"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )

    nvml = ctypes.CDLL("libnvidia-ml.so.1")
    if nvml.nvmlInit_v2() != 0:
        print("ERROR: nvmlInit_v2 failed", file=sys.stderr)
        return 1

    try:
        nvml.nvmlDeviceGetHandleByPciBusId_v2.argtypes = [
            ctypes.c_char_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        nvml.nvmlDeviceSetPowerManagementLimit.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        nvml.nvmlDeviceGetGpcClkMinMaxVfOffset.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int),
        ]
        nvml.nvmlDeviceSetGpcClkVfOffset.argtypes = [ctypes.c_void_p, ctypes.c_int]
        nvml.nvmlDeviceGetGpcClkVfOffset.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]

        targets: list[tuple[str, ctypes.c_void_p]] = []
        if pci_targets:
            for bdf in pci_targets:
                handle = ctypes.c_void_p()
                rc = nvml.nvmlDeviceGetHandleByPciBusId_v2(bdf.encode(), ctypes.byref(handle))
                if rc != 0:
                    print(f"{bdf}: failed to get NVML handle (rc={rc})", file=sys.stderr)
                    return 1
                targets.append((bdf, handle))
        else:
            cnt = ctypes.c_uint()
            if nvml.nvmlDeviceGetCount_v2(ctypes.byref(cnt)) != 0:
                print("ERROR: nvmlDeviceGetCount_v2 failed", file=sys.stderr)
                return 1
            indices = list(range(cnt.value)) if args.all else [args.gpu]
            for idx in indices:
                handle = ctypes.c_void_p()
                if nvml.nvmlDeviceGetHandleByIndex_v2(idx, ctypes.byref(handle)) != 0:
                    print(f"GPU{idx}: failed to get NVML handle", file=sys.stderr)
                    return 1
                targets.append((f"GPU{idx}", handle))

        for label, handle in targets:
            lo, hi = ctypes.c_int(), ctypes.c_int()
            rc_mm = nvml.nvmlDeviceGetGpcClkMinMaxVfOffset(
                handle, ctypes.byref(lo), ctypes.byref(hi)
            )
            rc_pl = nvml.nvmlDeviceSetPowerManagementLimit(handle, args.pl * 1000)

            if rc_mm == 0 and lo.value <= args.offset <= hi.value and (hi.value > 0 or args.offset == 0):
                rc_set = nvml.nvmlDeviceSetGpcClkVfOffset(handle, args.offset)
                if rc_set != 0:
                    print(
                        f"{label}: failed to set VF offset {args.offset:+d} MHz (rc={rc_set})",
                        file=sys.stderr,
                    )
                    return 1
                cur = ctypes.c_int()
                nvml.nvmlDeviceGetGpcClkVfOffset(handle, ctypes.byref(cur))
                print(
                    f"{label}: PL={args.pl}W (rc={rc_pl})  "
                    f"GPC_VF_OFFSET={cur.value:+d} MHz (range {lo.value}..{hi.value}) [OK]"
                )
            else:
                print(
                    f"{label}: PL={args.pl}W (rc={rc_pl})  "
                    f"VF offset locked ({lo.value}..{hi.value}), skipped offset [SAFE]"
                )
        return 0
    finally:
        nvml.nvmlShutdown()


if __name__ == "__main__":
    sys.exit(main())
