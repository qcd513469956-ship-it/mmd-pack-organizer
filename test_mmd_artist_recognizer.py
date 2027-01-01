#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""认组合模块模拟测试：假查询，不联网、不碰真实文件。"""
import os
import tempfile

from mmd_artist_recognizer import Recognizer, group_by_artist, judge


def rec(title, *artists):
    return {"title": title,
            "artist-credit": [{"artist": {"name": a}} for a in artists]}


def main():
    # 1. 歌名精确对上 + 只有一个组合 = 认准
    a, c, _ = judge("SCIENTIST", "", [rec("SCIENTIST", "TWICE")])
    assert (a, c) == ("TWICE", "认准"), (a, c)

    # 2. 同名歌多个组合 = 待确认，不猜
    a, c, _ = judge("Love", "", [rec("Love", "A组合"), rec("Love", "B组合")])
    assert (a, c) == ("", "待确认"), (a, c)

    # 3. 有组合线索且对上 = 认准；对不上 = 待确认
    a, c, _ = judge("Good Luck", "AOA", [rec("Good Luck", "AOA")])
    assert (a, c) == ("AOA", "认准"), (a, c)
    a, c, _ = judge("Good Luck", "AOA", [rec("Good Luck", "别的组合")])
    assert (a, c) == ("", "待确认"), (a, c)

    # 4. 查不到 / 没歌名 = 待确认
    assert judge("不存在的歌xyz", "", [])[1] == "待确认"

    with tempfile.TemporaryDirectory() as td:
        cache = os.path.join(td, "cache.json")
        calls = []

        def fake_fetch(title, hint=""):
            calls.append((title, hint))
            if title == "断网歌":
                raise OSError("network down")
            return [rec(title, "TWICE")]

        r = Recognizer(cache_path=cache, fetcher=fake_fetch,
                       sleep=lambda s: None, clock=lambda: 0.0)
        assert r.recognize("SCIENTIST")[1] == "认准"
        assert r.recognize("SCIENTIST")[1] == "认准"  # 第二次走缓存
        assert len(calls) == 1, calls  # 同一首歌只问一次
        # 5. 联网失败 = 待确认且不缓存，下次还能重试
        assert r.recognize("断网歌")[1] == "待确认"
        assert r.recognize("")[1] == "待确认"
        # 6. 缓存落盘后新实例能读回
        r2 = Recognizer(cache_path=cache, fetcher=fake_fetch,
                        sleep=lambda s: None, clock=lambda: 0.0)
        assert r2.recognize("SCIENTIST")[0] == "TWICE"
        assert len(calls) == 2, calls  # 只多了一次断网歌

    # 7. 按组合分组，待确认单独列
    groups, pending = group_by_artist([
        {"source": "a", "artist": "TWICE", "confidence": "认准", "basis": ""},
        {"source": "b", "artist": "TWICE", "confidence": "认准", "basis": ""},
        {"source": "c", "artist": "", "confidence": "待确认", "basis": ""},
    ])
    assert len(groups["TWICE"]) == 2 and len(pending) == 1

    print("认组合模拟测试 7 项全过（假查询，未联网、未碰真实文件）")


if __name__ == "__main__":
    main()
