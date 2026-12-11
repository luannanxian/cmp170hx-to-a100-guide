#!/usr/bin/env python3
"""CMP 170HX -> A100 FF 池 + 硬行列熔丝（Column Fuse）增量单窗安全烧写脚本

核心安全联锁设计：
  * 严格按 plan JSON 数组顺序执行（绝不按行号排序）：
      1) 先烧可逆 FF 金丝雀行，活体验证本窗 VPP 与 OTP 写入/回读正常；
      2) 再按计划顺序烧其余 FF 解锁行；
      3) 再按对烧硬行列熔丝增量 delta（如 6/7 -> 48/49 -> 22/23 -> 2/3）；
      4) 最后烧 DEVID 改标行压轴，确保前段异常时卡仍维持原厂 20C2 可启动。
  * 强制要求计划 JSON 显式提供本卡的 baseline_row0（无任何硬编码单卡默认值）。
  * 硬行白名单硬编码：{2, 3, 6, 7, 22, 23, 48, 49}，严禁触碰 row 0 / row 1（DSOV / DIS_PROGRAM）。
  * rows 6/7 硬编码封禁 bit 29（ECC_EN_CONTROL），防止误烧永久锁死硬件 ECC。
  * 硬行强制只写 0->1 增量 delta（FUSEWDATA = expected_after & ~cur），绝不写全字；
    且对每条硬行强制断言：
      - cur == expected_before（若已等于 expected_after 则按已完成跳过）
      - (cur & wdata) == 0 且 (cur | wdata) == expected_after
      - RIR 双布局安全：(wdata & 1) == 0 且 ((wdata >> 16) & 1) == 0
  * 每行写前/写后强检：DEBUGCTRL == 0 (RWL == 0)、FUSECTRL == IDLE、DSOV == 0、CRC == 0x55、
    PLM_F4 == 0xFFFFFFFF、EFP == 1、DIS_PROGRAM == 0、FUSEADDR 回读 == row。
  * 毒态拦截精准匹配 PRI 错误前缀 0xBADFxxxx / 0xBAD0xxxx（已修复旧脚本 `(v >> 24) == 0xBA`
    在 S4 全场回读时对出厂合法 0xBAxxxxxx OTP 数据行误报毒态的问题）。
  * 支持 --self-test <cold1.json> 离线无硬件校验计划与本卡基线 dump。

⚠️ 免责声明：
  OTP 熔丝（尤其是硬行列熔丝）为物理不可逆写入，任何跨卡照抄计划或参数错误均可能导致显卡永久损坏。
  本脚本按“现状（AS IS）”提供，仅供硬件研究参考，使用者须自行承担全部风险。
  运行时硬件访问依赖上游开源项目 dalzyu/pico-ga100vfi 的 host/ga100vfi/bar0.py（通过 --host-dir 或
  环境变量 GA100VFI_HOST_DIR 指定路径）。

用法示例:
  # 1. 离线静态核验（无需硬件、无需 pico-ga100vfi）
  python3 scripts/burn_col_ff.py --plan plan.json --self-test cold1.json

  # 2. 金窗命中并 --hold 后，先跑窗内只读预检（不加 --commit）
  sudo python3 scripts/burn_col_ff.py --host-dir /path/to/pico-ga100vfi/host \
      --bdf 0000:XX:00.0 --plan plan.json

  # 3. 确认 dry-run 全绿后正式提交，并做 0..487 全场 diff 校验
  sudo python3 scripts/burn_col_ff.py --host-dir /path/to/pico-ga100vfi/host \
      --bdf 0000:XX:00.0 --plan plan.json \
      --commit --before cold1.json --save-after after.json

退出码：
  0 成功；2 参数/计划校验失败；3 预检失败；4 arming 失败；5 基线不符；
  6 回读不符；7 控制器异常/毒态；8 烧后 diff 不符
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time

FUSECTRL = 0x00820000
FUSEADDR = 0x00820004
FUSERDATA = 0x00820008
FUSEWDATA = 0x0082000C
EN_SW_OVERRIDE = 0x00820040
DEBUGCTRL = 0x00820060
CRC_STATUS = 0x00820070
EFP = 0x00820078
DIS_PROGRAM = 0x0082007C
DSOV = 0x00820084
IFF_RECORD = 0x00820088
PLM_F4 = 0x008200F4
PLM_F8 = 0x008200F8
PRIV_MASK = 0x008200FC
SBFE = 0x00821108
WDATA_WR_SECURE = 0x0082048C

CMD_READ, CMD_WRITE, CMD_SENSE = 1, 2, 3
IDLE = 0xE0040000
FF_ROW_MIN, FF_ROW_MAX = 222, 486  # 保留 row 487 为紧邻 IFF 窗（488..507）前的空白保护行
COL_ROW_ALLOWLIST = frozenset({2, 3, 6, 7, 22, 23, 48, 49})
ECC_EN_CONTROL_BIT = 29  # rows 6/7 bit 29: 置 1 会永久锁死硬件 ECC，绝对禁止写入
DIFF_MAX = 487  # IFF 窗 488-507 在金窗下读数与冷态不同，不参与 diff


class Fail(Exception):
    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code = code


def h32(v) -> int:
    try:
        val = int(v, 16) if isinstance(v, str) else int(v)
    except (TypeError, ValueError) as exc:
        raise Fail(2, "无效的 32 位十六进制数值: %r" % (v,)) from exc
    if not (0 <= val <= 0xFFFFFFFF):
        raise Fail(2, "数值超出 32 位无符号范围: 0x%x" % val)
    return val


def file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def is_pri_poison(v: int) -> bool:
    """识别 GA100 BAR0 PRI 毒态（0xBADFxxxx / 0xBAD0xxxx）。

    注意：
      * 0xFFFFFFFF 是 PRIV_MASK / PLM 的合法全开值，不能一概视作毒态；
      * 不能用 `(v >> 24) == 0xBA`，否则部分出厂合法的 0xBAxxxxxx OTP 数据行会误报。
    """
    return (v >> 16) in (0xBADF, 0xBAD0)


def load_dump(path: str) -> dict[int, int]:
    with open(path, "r", encoding="utf-8") as f:
        d = json.load(f)
    if isinstance(d, dict) and "rows" in d:
        return {i: h32(v) for i, v in enumerate(d["rows"])}
    if isinstance(d, dict) and "ff_rows" in d:
        return {int(k): h32(v) for k, v in d["ff_rows"].items()}
    if isinstance(d, dict):
        return {int(k): h32(v) for k, v in d.items()}
    raise Fail(2, "无法识别的 dump 格式: %s" % path)


def validate_plan(plan_obj: dict) -> tuple[int, list[dict]]:
    if "baseline_row0" not in plan_obj:
        raise Fail(2, "计划缺少 baseline_row0（必须显式填写本卡 cold1 dump 的 row 0 基线值）")
    baseline_row0 = h32(plan_obj["baseline_row0"])
    if baseline_row0 in (0, 0xFFFFFFFF):
        raise Fail(2, "计划 baseline_row0=0x%08x 非法" % baseline_row0)

    items = plan_obj.get("burn")
    if not isinstance(items, list) or not items:
        raise Fail(2, "计划 burn 为空或格式错误")

    seen_rows = set()
    parsed = []
    for idx, raw in enumerate(items):
        kind = raw.get("kind")
        row = int(raw["row"])
        exp_before = h32(raw["expected_before"])
        wdata = h32(raw["write_wdata"])
        exp_after = h32(raw["expected_after"])

        if row in seen_rows:
            raise Fail(2, "计划中 row %d 重复出现" % row)
        seen_rows.add(row)

        if row in (0, 1):
            raise Fail(2, "绝对禁止写入 row 0 / row 1（DSOV / DIS_PROGRAM 门控行）")
        if wdata in (0, 0xFFFFFFFF):
            raise Fail(2, "row %d write_wdata=0x%08x 非法" % (row, wdata))
        if (exp_before & wdata) != 0:
            raise Fail(
                2,
                "row %d expected_before(0x%08x) 与 delta(0x%08x) 存在重叠位"
                % (row, exp_before, wdata),
            )
        if (exp_before | wdata) != exp_after:
            raise Fail(
                2,
                "row %d 算术不闭合: 0x%08x | 0x%08x != 0x%08x"
                % (row, exp_before, wdata, exp_after),
            )

        if kind == "ff":
            if not (FF_ROW_MIN <= row <= FF_ROW_MAX):
                raise Fail(2, "FF row %d 越界（只允许 %d..%d）" % (row, FF_ROW_MIN, FF_ROW_MAX))
            if exp_before != 0:
                raise Fail(2, "FF row %d 必须要求烧前为 0x00000000" % row)
            if (wdata >> 5) & 1:
                raise Fail(2, "FF row %d bit5=1（IFF 域），拒绝" % row)
        elif kind == "col":
            if row not in COL_ROW_ALLOWLIST:
                raise Fail(
                    2,
                    "列熔丝 row %d 不在白名单 %s 中，拒绝" % (row, sorted(COL_ROW_ALLOWLIST)),
                )
            if row in (6, 7) and ((wdata >> ECC_EN_CONTROL_BIT) & 1):
                raise Fail(
                    2,
                    "列熔丝 row %d 禁止置位 bit %d（ECC_EN_CONTROL 会永久锁死硬件 ECC），拒绝"
                    % (row, ECC_EN_CONTROL_BIT),
                )
            lo_en = wdata & 1
            hi_en = (wdata >> 16) & 1
            if lo_en != 0 or hi_en != 0:
                raise Fail(
                    2,
                    "列熔丝 row %d delta=0x%08x 未通过 RIR 双布局安全校验 (lo_en=%d, hi_en=%d)"
                    % (row, wdata, lo_en, hi_en),
                )
            if wdata == exp_after and exp_before != 0:
                raise Fail(2, "列熔丝 row %d 疑似误写全字而非 delta，拒绝" % row)
        else:
            raise Fail(2, "第 %d 项未知 kind=%r（只允许 'ff' 或 'col'）" % (idx, kind))

        parsed.append(
            {
                "kind": kind,
                "row": row,
                "expected_before": exp_before,
                "write_wdata": wdata,
                "expected_after": exp_after,
                "fields": raw.get("fields", []),
            }
        )
    return baseline_row0, parsed


def rd(bar, off: int, what: str) -> int:
    v = bar.rd32(off)
    if is_pri_poison(v):
        raise Fail(7, "%s 读到 0x%08x：PRI 控制器毒态，立即停止所有 BAR0 读" % (what, v))
    return v


def wait_idle(bar, timeout: float = 6.0) -> int:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        c = rd(bar, FUSECTRL, "FUSECTRL")
        if c == IDLE:
            return c
        if c == 0xFFFFFFFF:
            raise Fail(7, "FUSECTRL 读全 1：BAR0 已死")
        time.sleep(0.001)
    raise Fail(7, "FUSECTRL 未回 IDLE: 0x%08x" % rd(bar, FUSECTRL, "FUSECTRL"))


def read_row(bar, row: int) -> int:
    bar.wr32(FUSEADDR, row)
    if rd(bar, FUSEADDR, "FUSEADDR") != row:
        raise Fail(7, "FUSEADDR 未锁存: row %d" % row)
    bar.wr32(FUSECTRL, CMD_READ)
    wait_idle(bar)
    val = bar.rd32(FUSERDATA)
    # 原始 OTP 字本身可能巧合以 0xBADF/0xBAD0 开头：复核 FUSECTRL/DSOV 区分真实毒态与合法数据字
    if is_pri_poison(val):
        ctrl = rd(bar, FUSECTRL, "FUSECTRL")
        dsov = rd(bar, DSOV, "DSOV")
        if ctrl != IDLE or dsov != 0:
            raise Fail(
                7,
                "row %d FUSERDATA=0x%08x 且控制器异常 (ctrl=0x%08x dsov=0x%x)"
                % (row, val, ctrl, dsov),
            )
    return val


def read_rows(bar, lo: int, hi: int) -> dict[int, int]:
    return {r: read_row(bar, r) for r in range(lo, hi + 1)}


def preflight(bar, baseline_row0: int, items: list[dict]) -> list[dict]:
    ctrl = rd(bar, FUSECTRL, "FUSECTRL")
    if ctrl == 0xFFFFFFFF:
        raise Fail(3, "FUSECTRL 读全 1：BAR0 已死")
    dsov = rd(bar, DSOV, "DSOV")
    crc = rd(bar, CRC_STATUS, "CRC_STATUS") & 0xFF
    plm = rd(bar, PRIV_MASK, "PRIV_MASK")
    dbg = rd(bar, DEBUGCTRL, "DEBUGCTRL")
    disprog = rd(bar, DIS_PROGRAM, "DIS_PROGRAM")
    iff_rec = rd(bar, IFF_RECORD, "IFF_RECORD")
    iff_start = iff_rec & 0xFFFF
    print(
        "  FUSECTRL=0x%08x DSOV=0x%08x CRC=0x%02x PRIV=0x%08x DEBUGCTRL=0x%x DIS_PROGRAM=0x%x IFF_START=%d (0x%08x)"
        % (ctrl, dsov, crc, plm, dbg, disprog, iff_start, iff_rec)
    )
    if dsov != 0:
        raise Fail(3, "DSOV != 0：金窗未命中或已丢失")
    if crc != 0x55:
        raise Fail(3, "CRC != 0x55：窗状态异常")
    if ctrl != IDLE:
        raise Fail(3, "FUSECTRL 不是 IDLE")
    if dbg != 0:
        raise Fail(3, "DEBUGCTRL != 0（RWL 可能置位，RIR 域）：拒绝写")
    if disprog != 0:
        raise Fail(3, "DIS_PROGRAM != 0")
    if plm != 0xFFFFFFFF:
        raise Fail(3, "PRIV_MASK != 0xffffffff：near-miss 状态，不能烧")
    ff_items = [it["row"] for it in items if it["kind"] == "ff"]
    if ff_items and FF_ROW_MIN <= iff_start <= 511 and max(ff_items) >= iff_start - 1:
        raise Fail(
            3,
            "计划最大 FF 行 (%d) 触及或越过本卡动态 IFF 起点 (iff_start=%d，至少须保留 1 行保护间隔)"
            % (max(ff_items), iff_start),
        )

    row0 = read_row(bar, 0)
    print("  row 0 = 0x%08x (expect 0x%08x)" % (row0, baseline_row0))
    if row0 != baseline_row0:
        raise Fail(3, "row 0 不匹配本卡基线（拒绝烧写）")

    pending = []
    for it in items:
        r = it["row"]
        cur = read_row(bar, r)
        if cur == it["expected_before"]:
            print(
                "  [PENDING %-3s] row %3d: cur=0x%08x  delta=0x%08x  -> expect=0x%08x"
                % (it["kind"], r, cur, it["write_wdata"], it["expected_after"])
            )
            pending.append(it)
        elif cur == it["expected_after"]:
            print("  [DONE    %-3s] row %3d: 已是目标值 0x%08x，跳过" % (it["kind"], r, cur))
        else:
            raise Fail(
                5,
                "row %d 现值 0x%08x 既非 expected_before(0x%08x) 也非 expected_after(0x%08x)"
                % (r, cur, it["expected_before"], it["expected_after"]),
            )
    return pending


def arm(bar):
    bar.wr32(EN_SW_OVERRIDE, 1)
    if rd(bar, EN_SW_OVERRIDE, "EN_SW_OVERRIDE") != 1:
        raise Fail(4, "EN_SW_OVERRIDE 未锁住")
    bar.wr32(FUSECTRL, CMD_SENSE)
    time.sleep(0.2)  # 状态机起步，避免抓到旧 IDLE
    wait_idle(bar)
    # SENSE 会把影子字拉回熔丝值，EN_SW_OVERRIDE 须再次置 1
    bar.wr32(EN_SW_OVERRIDE, 1)

    checks = [
        ("EN_SW_OVERRIDE", rd(bar, EN_SW_OVERRIDE, "EN_SW_OVERRIDE"), 1),
        ("FUSECTRL", rd(bar, FUSECTRL, "FUSECTRL"), IDLE),
        ("DEBUGCTRL", rd(bar, DEBUGCTRL, "DEBUGCTRL"), 0),
        ("DSOV", rd(bar, DSOV, "DSOV"), 0),
        ("CRC", rd(bar, CRC_STATUS, "CRC_STATUS") & 0xFF, 0x55),
        ("EFP", rd(bar, EFP, "EFP"), 1),
        ("DIS_PROGRAM", rd(bar, DIS_PROGRAM, "DIS_PROGRAM"), 0),
        ("PLM_f8", rd(bar, PLM_F8, "PLM_f8"), 0xFFFFFFFF),
        ("PRIV_MASK", rd(bar, PRIV_MASK, "PRIV_MASK"), 0xFFFFFFFF),
    ]
    ok = True
    for name, got, want in checks:
        mark = "ok " if got == want else "FAIL"
        print("  [%s] %-14s 0x%08x (want 0x%08x)" % (mark, name, got, want))
        ok = ok and (got == want)
    if not ok:
        raise Fail(4, "arming 9 项断言未全过")

    bar.wr32(SBFE, 0)
    if rd(bar, SBFE, "SBFE") != 0:
        raise Fail(4, "SBFE 未清零")
    bar.wr32(WDATA_WR_SECURE, 0)
    if rd(bar, WDATA_WR_SECURE, "WDATA_WR_SECURE") != 0:
        raise Fail(4, "WDATA_WR_SECURE 未清零")
    plm4 = rd(bar, PLM_F4, "PLM_f4")
    print("  PLM_f4 = 0x%08x" % plm4)
    if plm4 != 0xFFFFFFFF:
        raise Fail(4, "PLM_f4 未全开：写通路未解锁")


def pre_write_guard(bar, row: int):
    ctrl = rd(bar, FUSECTRL, "FUSECTRL")
    crc = rd(bar, CRC_STATUS, "CRC_STATUS") & 0xFF
    dsov = rd(bar, DSOV, "DSOV")
    dbg = rd(bar, DEBUGCTRL, "DEBUGCTRL")
    plm4 = rd(bar, PLM_F4, "PLM_f4")
    efp = rd(bar, EFP, "EFP")
    disprog = rd(bar, DIS_PROGRAM, "DIS_PROGRAM")
    if (
        ctrl != IDLE
        or crc != 0x55
        or dsov != 0
        or dbg != 0
        or plm4 != 0xFFFFFFFF
        or efp != 1
        or disprog != 0
    ):
        raise Fail(
            7,
            "写 row %d 前门控异常: ctrl=0x%08x crc=0x%02x dsov=0x%x dbg=0x%x plm4=0x%08x efp=%d dis=%d"
            % (row, ctrl, crc, dsov, dbg, plm4, efp, disprog),
        )


def post_write_guard(bar, row: int):
    ctrl = rd(bar, FUSECTRL, "FUSECTRL")
    crc = rd(bar, CRC_STATUS, "CRC_STATUS") & 0xFF
    dsov = rd(bar, DSOV, "DSOV")
    dbg = rd(bar, DEBUGCTRL, "DEBUGCTRL")
    if ctrl != IDLE or crc != 0x55 or dsov != 0 or dbg != 0:
        raise Fail(
            7,
            "row %d 之后控制器异常: ctrl=0x%08x crc=0x%02x dsov=0x%x dbg=0x%x"
            % (row, ctrl, crc, dsov, dbg),
        )


def burn_item(bar, it: dict):
    kind = it["kind"]
    row = it["row"]
    exp_before = it["expected_before"]
    wdata = it["write_wdata"]
    exp_after = it["expected_after"]

    pre_write_guard(bar, row)
    cur = read_row(bar, row)
    if cur == exp_after:
        print("  [SKIP %-3s] row %3d 已是目标值 0x%08x" % (kind, row, cur))
        return
    if cur != exp_before:
        raise Fail(
            5,
            "写前复核 row %d 现值 0x%08x != expected_before 0x%08x" % (row, cur, exp_before),
        )

    delta = exp_after & (~cur & 0xFFFFFFFF)
    if delta != wdata:
        raise Fail(
            2,
            "row %d 计算 delta(0x%08x) != 计划 write_wdata(0x%08x)" % (row, delta, wdata),
        )

    bar.wr32(FUSEADDR, row)
    if rd(bar, FUSEADDR, "FUSEADDR") != row:
        raise Fail(7, "FUSEADDR 未锁存: row %d" % row)
    bar.wr32(FUSEWDATA, delta)
    bar.wr32(FUSECTRL, CMD_WRITE)
    wait_idle(bar)

    back = read_row(bar, row)
    if back != exp_after:
        raise Fail(6, "row %d 回读不符: got 0x%08x != expect 0x%08x" % (row, back, exp_after))
    post_write_guard(bar, row)
    print(
        "  [OK   %-3s] row %3d: 0x%08x + delta 0x%08x -> 0x%08x  回读一致"
        % (kind, row, cur, delta, back)
    )


def run_self_test(plan_path: str, dump_path: str) -> int:
    with open(plan_path, "r", encoding="utf-8") as f:
        plan_obj = json.load(f)
    baseline_row0, items = validate_plan(plan_obj)
    dump = load_dump(dump_path)
    print("Plan SHA256: %s" % file_sha256(plan_path))
    print("Dump: %s (%d rows)" % (dump_path, len(dump)))
    if dump.get(0) != baseline_row0:
        raise Fail(
            5,
            "self-test row 0 不匹配: 0x%08x != 0x%08x" % (dump.get(0, -1), baseline_row0),
        )
    print("  [OK] row 0 = 0x%08x" % dump[0])
    for it in items:
        r = it["row"]
        if r not in dump:
            raise Fail(5, "self-test dump 缺少 row %d" % r)
        cur = dump[r]
        if cur != it["expected_before"]:
            raise Fail(
                5,
                "self-test row %d 不匹配: dump=0x%08x != expected_before=0x%08x"
                % (r, cur, it["expected_before"]),
            )
        delta = it["expected_after"] & (~cur & 0xFFFFFFFF)
        if delta != it["write_wdata"]:
            raise Fail(
                2,
                "self-test row %d delta 不符: 0x%08x != 0x%08x" % (r, delta, it["write_wdata"]),
            )
        print(
            "  [OK %-3s] row %3d: cur=0x%08x  delta=0x%08x  -> after=0x%08x  fields=%s"
            % (it["kind"], r, cur, delta, it["expected_after"], ",".join(it["fields"]))
        )
    print("SELF-TEST PASS (%d items, exact order: %s)" % (len(items), [it["row"] for it in items]))
    return 0


def load_bar0_class(host_dir: str | None):
    if host_dir:
        sys.path.insert(0, os.path.abspath(host_dir))
    try:
        from ga100vfi.bar0 import Bar0
    except ImportError as exc:
        raise Fail(
            2,
            "无法导入 ga100vfi.bar0：请通过 --host-dir 或环境变量 GA100VFI_HOST_DIR 指向 "
            "dalzyu/pico-ga100vfi 的 host 目录（%s）" % exc,
        ) from exc
    return Bar0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="CMP 170HX -> A100 FF 池与硬行列熔丝增量安全烧写工具"
    )
    ap.add_argument("--bdf", help="目标 GPU 的 PCI BDF，如 0000:XX:00.0")
    ap.add_argument("--plan", required=True, help="烧写计划 JSON 路径（须由本卡 cold1 dump 独立派生）")
    ap.add_argument("--commit", action="store_true", help="真正执行烧写（默认仅只读 dry-run）")
    ap.add_argument("--single", type=int, help="只烧计划中的指定单行（如先试烧金丝雀行）")
    ap.add_argument("--before", help="烧前基线 JSON，用于 S4 全场 0..487 diff 核对")
    ap.add_argument("--save-after", help="保存烧后 0..487 dump JSON")
    ap.add_argument("--self-test", help="离线对指定 dump JSON 做纯静态校验（不访问硬件）")
    ap.add_argument(
        "--host-dir",
        default=os.environ.get("GA100VFI_HOST_DIR"),
        help="pico-ga100vfi/host 目录路径（也可通过环境变量 GA100VFI_HOST_DIR 指定）",
    )
    a = ap.parse_args()

    if a.self_test:
        return run_self_test(a.plan, a.self_test)

    if not a.bdf:
        raise Fail(2, "非 --self-test 模式必须提供 --bdf")

    with open(a.plan, "r", encoding="utf-8") as f:
        plan_obj = json.load(f)
    baseline_row0, items = validate_plan(plan_obj)
    by_row = {it["row"]: it for it in items}
    print("Plan SHA256: %s" % file_sha256(a.plan))
    print("计划 %d 行（严格执行序）：%s" % (len(items), [it["row"] for it in items]))

    Bar0 = load_bar0_class(a.host_dir)

    with Bar0(a.bdf) as bar:
        print("== S0 只读预检 ==")
        pending = preflight(bar, baseline_row0, items)

        if not a.commit:
            print(
                "== dry-run 通过；待烧 %d 行（顺序）：%s =="
                % (len(pending), [it["row"] for it in pending])
            )
            return 0

        print("== S1 主动验窗与 Arming ==")
        arm(bar)

        if a.single is not None:
            if a.single not in by_row:
                raise Fail(2, "row %d 不在计划里" % a.single)
            run_list = [by_row[a.single]]
        else:
            run_list = items  # 严格保持计划数组顺序（金丝雀优先、身份压轴）

        print("== S2/S3 顺序烧写（%d 行）==" % len(run_list))
        for it in run_list:
            burn_item(bar, it)

        print("== S4 全场 0..%d 核对 ==" % DIFF_MAX)
        after = read_rows(bar, 0, DIFF_MAX)
        if a.save_after:
            with open(a.save_after, "w", encoding="utf-8") as f:
                json.dump({str(k): "0x%08x" % v for k, v in after.items()}, f, indent=1)
            print("  已保存烧后 dump: %s" % a.save_after)

        if a.before:
            before = load_dump(a.before)
            common = sorted(set(before) & set(after))
            changed = [r for r in common if before[r] != after[r]]
            print("  0..%d 变化行：%s" % (DIFF_MAX, changed))
            unexpected = [r for r in changed if r not in by_row]
            if unexpected:
                raise Fail(8, "出现计划外的变化行: %s" % unexpected)
            missing = [it["row"] for it in run_list if after.get(it["row"]) != it["expected_after"]]
            if missing:
                raise Fail(8, "本次应落位的行未落位: %s" % missing)
            print("  diff 精确匹配计划，无计划外变更 ✓")

        print(
            "烧写全部完成。请立刻备份 after.json → 彻底断市电 >=60s（若已烧 DEVID 则跳过 park）"
            "→ 断电撤探针 → 冷启验收。"
        )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Fail as e:
        print("STOP(%d): %s" % (e.code, e), file=sys.stderr)
        sys.exit(e.code)
