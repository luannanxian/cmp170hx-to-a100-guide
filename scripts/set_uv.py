#!/usr/bin/env python3
"""A100 80GB PCIe 轻量 NVML 降压偏移与功耗墙设置工具（纯 Python 标准库，零外部依赖）。

前置条件：
  官方开源驱动（615/620+）已通过 NVreg_RegistryBinaryFilePerDevice 内存级 romOverride
  解锁 GPC VF 频率偏移与功耗墙范围。

用法示例：
  # 单卡 / 多卡统一启用 250 W 低温高能效档（自动跳过未解锁 VF 偏移的卡）
  sudo python3 set_uv.py --all --offset 120 --pl 250

  # 仅对 GPU 0 设置 300 W / +120 MHz 甜点档
  sudo python3 set_uv.py --gpu 0 --offset 120 --pl 300

  # 恢复默认
  sudo python3 set_uv.py --all --offset 0 --pl 300
"""
from __future__ import annotations

import argparse
import ctypes
import subprocess
import sys


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Set A100 80GB PCIe GPC VF clock offset and power limit via NVML."
    )
    ap.add_argument("--gpu", type=int, default=0, help="目标 GPU 索引（默认 0）")
    ap.add_argument("--all", action="store_true", help="对全部已解锁 VF 偏移的 GPU 生效")
    ap.add_argument("--offset", type=int, required=True, help="核心 VF 偏移 MHz（常规建议 0..150）")
    ap.add_argument("--pl", type=int, default=250, help="功耗墙 W（常见范围 100..300，默认 250）")
    args = ap.parse_args()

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
        cnt = ctypes.c_uint()
        if nvml.nvmlDeviceGetCount_v2(ctypes.byref(cnt)) != 0:
            print("ERROR: nvmlDeviceGetCount_v2 failed", file=sys.stderr)
            return 1

        nvml.nvmlDeviceSetPowerManagementLimit.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        nvml.nvmlDeviceGetGpcClkMinMaxVfOffset.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int),
        ]
        nvml.nvmlDeviceSetGpcClkVfOffset.argtypes = [ctypes.c_void_p, ctypes.c_int]
        nvml.nvmlDeviceGetGpcClkVfOffset.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]

        indices = list(range(cnt.value)) if args.all else [args.gpu]
        for idx in indices:
            handle = ctypes.c_void_p()
            if nvml.nvmlDeviceGetHandleByIndex_v2(idx, ctypes.byref(handle)) != 0:
                print(f"GPU{idx}: failed to get NVML handle", file=sys.stderr)
                return 1

            lo, hi = ctypes.c_int(), ctypes.c_int()
            rc_mm = nvml.nvmlDeviceGetGpcClkMinMaxVfOffset(
                handle, ctypes.byref(lo), ctypes.byref(hi)
            )
            rc_pl = nvml.nvmlDeviceSetPowerManagementLimit(handle, args.pl * 1000)

            if rc_mm == 0 and lo.value <= args.offset <= hi.value and (hi.value > 0 or args.offset == 0):
                rc_set = nvml.nvmlDeviceSetGpcClkVfOffset(handle, args.offset)
                if rc_set != 0:
                    print(f"GPU{idx}: failed to set VF offset {args.offset:+d} MHz (rc={rc_set})", file=sys.stderr)
                    return 1
                cur = ctypes.c_int()
                nvml.nvmlDeviceGetGpcClkVfOffset(handle, ctypes.byref(cur))
                print(
                    f"GPU{idx}: PL={args.pl}W (rc={rc_pl})  "
                    f"GPC_VF_OFFSET={cur.value:+d} MHz (range {lo.value}..{hi.value}) [OK]"
                )
            else:
                print(
                    f"GPU{idx}: PL={args.pl}W (rc={rc_pl})  "
                    f"VF offset locked ({lo.value}..{hi.value}), skipped offset [SAFE]"
                )
        return 0
    finally:
        nvml.nvmlShutdown()


if __name__ == "__main__":
    sys.exit(main())
