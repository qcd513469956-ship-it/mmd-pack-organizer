#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""移动/撤销模块模拟测试：只在临时目录造假包，绝不碰真实文件。"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mmd_pack_mover as mv


def make_pack(root, rel):
    p = os.path.join(root, rel)
    os.makedirs(p)
    open(os.path.join(p, "song.mp3"), "w").close()
    open(os.path.join(p, "motion.vmd"), "w").close()
    return p


def main():
    tmp = tempfile.mkdtemp(prefix="mmd-mover-test-")
    passed = []
    try:
        src_root = os.path.join(tmp, "MMDD跳舞vmd")
        dest_root = os.path.join(tmp, "MMDD已整理")
        a = make_pack(src_root, "杂/AOA - Good Luck")
        b = make_pack(src_root, "别处/AOA - Good Luck")      # 同名撞车
        c = make_pack(src_root, "中文歌包")                   # 没组合
        d = make_pack(dest_root, "TWICE/已整理过的包")        # 已在目标里

        plan, skipped = mv.build_plan([
            {"source": a, "artist": "AOA", "basis": "包名含组合"},
            {"source": b, "artist": "AOA", "basis": "包名含组合"},
            {"source": c, "artist": "", "basis": "没写组合"},
            {"source": d, "artist": "TWICE", "basis": "已整理"},
        ], dest_root)
        assert len(plan) == 2 and len(skipped) == 2, (plan, skipped)
        passed.append("没组合跳过、已整理不重复搬")

        done, failed = mv.execute_plan(plan, dest_root)
        assert len(done) == 2 and not failed, failed
        assert os.path.isdir(os.path.join(dest_root, "AOA", "AOA - Good Luck"))
        assert os.path.isdir(os.path.join(dest_root, "AOA", "AOA - Good Luck (1)"))
        assert os.path.isdir(c), "没组合的包必须原地不动"
        assert os.path.isdir(os.path.join(src_root, "杂")), "搬空的旧空壳保留"
        ledger = mv.load_ledger(dest_root)
        assert len(ledger) == 2 and all(e["status"] == "moved" for e in ledger)
        assert all(e["original"] and e["destination"] for e in ledger)
        passed.append("整包搬入组合文件夹、同名加(1)不覆盖、账本记原始路径")

        # 单个撤销：只退第一个
        first = done[0]
        undone, problems = mv.undo(dest_root, {first["id"]})
        assert len(undone) == 1 and not problems, problems
        assert os.path.isdir(first["original"])
        assert os.path.isdir(os.path.join(dest_root, "AOA", "AOA - Good Luck (1)"))
        passed.append("单个撤销只退那一个、其余不动")

        # 原位置被占时拒绝覆盖
        second = done[1]
        os.makedirs(second["original"])
        undone, problems = mv.undo(dest_root, {second["id"]})
        assert not undone and problems and "不覆盖" in problems[0][1]
        assert os.path.isdir(second["destination"]), "拒绝时包必须留在新位置"
        shutil.rmtree(second["original"])
        passed.append("原始位置被占时停下报告、绝不覆盖")

        # 整批撤销剩余
        undone, problems = mv.undo(dest_root)
        assert len(undone) == 1 and not problems, problems
        assert os.path.isdir(second["original"])
        assert all(e["status"] == "undone" for e in mv.load_ledger(dest_root))
        passed.append("整批撤销按账本退回原始位置")

        # 包被手动搬走时报告不猜
        e = make_pack(src_root, "杂/TWICE - SCIENTIST")
        plan2, _ = mv.build_plan(
            [{"source": e, "artist": "TWICE", "basis": "包名含组合"}], dest_root)
        done2, _ = mv.execute_plan(plan2, dest_root)
        shutil.move(done2[0]["destination"], os.path.join(tmp, "被手动搬走"))
        undone, problems = mv.undo(dest_root, {done2[0]["id"]})
        assert not undone and problems and "不猜" in problems[0][1]
        passed.append("包被手动搬走时停下报告、不猜不乱动")

        print(f"全部 {len(passed)} 项模拟测试通过：")
        for i, name in enumerate(passed, 1):
            print(f"  {i}. {name}")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
