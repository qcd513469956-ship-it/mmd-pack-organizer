#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""选择界面逻辑测试：假目录+假联网，不碰真实文件。"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mmd_organizer_gui as gui


def make_pack(root, rel, song="song.mp3"):
    p = os.path.join(root, rel)
    os.makedirs(p)
    open(os.path.join(p, song), "w").close()
    open(os.path.join(p, "motion.vmd"), "w").close()
    return p


class FakeRecognizer:
    def recognize(self, title, hint="", duration_s=None):
        if title.upper() == "SCIENTIST":
            return "TWICE", "认准", "歌名精确对上，只有一个组合（TWICE）"
        return "", "待确认", "分不清，先不动"


def main():
    tmp = tempfile.mkdtemp(prefix="mmd-gui-test-")
    passed = []
    try:
        root = os.path.join(tmp, "MMDD跳舞vmd")
        dest = os.path.join(tmp, "MMDD已整理")
        # 来源1：规范包，父文件夹就是组合名
        make_pack(root, "G1MMD Animations/MMD 13/AOA/AOA - Good Luck",
                  "AOA - Good Luck.wav")
        # 来源2：没写组合，靠联网认
        make_pack(root, "跳舞动作数据/vmd/211121 SCIENTIST (TikTok ver.)",
                  "SCIENTIST.wav")
        # 来源3：中文无组合，认不出
        make_pack(root, "中文包/寄明月", "寄明月.mp3")

        sources = gui.list_sources(root)
        assert len(sources) == 3, sources
        assert gui.list_sources(os.path.join(tmp, "不存在")) == []
        passed.append("列出来源文件夹只列一层、不存在返回空")

        # 只选来源1扫描：多线索一致，不联网也认准
        rows, loose, arc = gui.scan_sources([sources[0]])
        assert len(rows) == 1 and rows[0]["confidence"] == "认准", rows
        assert rows[0]["artist"] == "AOA"
        passed.append("只扫选中的来源；多线索一致直接认准不用联网")

        # 来源2+3 联网认：SCIENTIST 认准 TWICE，寄明月待确认
        rows2, _, _ = gui.scan_sources(sources[1:], FakeRecognizer())
        by_title = {r["title"]: r for r in rows2}
        assert by_title["SCIENTIST"]["artist"] == "TWICE"
        assert by_title["SCIENTIST"]["confidence"] == "认准"
        assert by_title["寄明月"]["confidence"] == "待确认"
        passed.append("没写组合的联网认；认不准标待确认")

        # 批准过滤：待确认的勾了也不进移动计划
        all_rows = rows + rows2
        checked = {r["source"] for r in all_rows}
        packs = gui.approved_packs(all_rows, checked)
        assert len(packs) == 2, packs
        assert {p["artist"] for p in packs} == {"AOA", "TWICE"}
        passed.append("批准只搬认准的，待确认勾了也不搬")

        # 进度标记：处理过的来源记得住
        gui.mark_processed(dest, sources[0], "搬 1 个")
        progress = gui.load_progress(dest)
        assert os.path.abspath(sources[0]) in progress
        assert os.path.abspath(sources[1]) not in progress
        passed.append("处理过的来源标记号，没处理的没记号")

        print(f"选择界面逻辑测试 {len(passed)} 项全过：")
        for i, name in enumerate(passed, 1):
            print(f"  {i}. {name}")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
