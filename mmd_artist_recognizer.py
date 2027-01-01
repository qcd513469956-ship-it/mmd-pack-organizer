#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MMD 动作包联网认组合（MusicBrainz，2027-01-01 下午补齐）

规矩（《MMD整理工具规矩定版》第 3、14、15 条）：
- 只发歌名（有组合线索时带上核对），不上传歌曲文件、不发本地路径。
- 每秒最多 1 次查询，结果缓存到本地 JSON，同一首歌不重复问。
- 认准才给组合：歌名对上 + 只有一个组合候选（或与已有线索一致）。
  同名歌多个组合、查不到、网络失败，一律标待确认，包原地不动、不猜。
- 联网认出的按组合成批分组，界面里一键批准整批（本模块只出分组预览，
  移动仍走 mmd_pack_mover 的账本先行 + 可撤销）。

用法（预览 CSV 进、分组预览 CSV 出，不移动任何文件）：
    python mmd_artist_recognizer.py 预览清单.csv --out 认组合预览.csv
"""
import argparse
import csv
import json
import os
import re
import time
import urllib.error
import urllib.parse
import threading
import urllib.request

API = "https://musicbrainz.org/ws/2/recording/"
USER_AGENT = "MMDPackOrganizer/0.1 (personal MMD pack organizer)"
CACHE_NAME = "musicbrainz_cache_v4.json"  # 换名丢弃旧版查错的缓存
MIN_INTERVAL = 1.25  # MusicBrainz 要求平均每秒不超过 1 次，留足余量防限流


def _norm(s):
    return re.sub(r"[\s\-_·.'’!！?？,，]+", "", (s or "").lower())


def _escape_query(s):
    """转义 Lucene 查询特殊字符，歌名带引号/括号也不会把查询弄坏（400）。"""
    return re.sub(r'([+\-!(){}\[\]^"~*?:\\/])', r"\\\1", s or "")


def fetch_recordings(title, artist_hint=""):
    """查 MusicBrainz。只发歌名和组合线索。返回 recordings 列表。"""
    query = f'recording:"{_escape_query(title)}"'
    if artist_hint:
        query += f' AND artist:"{_escape_query(artist_hint)}"'
    url = API + "?" + urllib.parse.urlencode(
        {"query": query, "fmt": "json", "limit": 25})
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.load(resp)
    return data.get("recordings", [])


def _as_recordings(triples):
    out = []
    for t, a, length_ms in triples:
        if t and a:
            r = {"title": t, "artist-credit": [{"name": a}]}
            if length_ms:
                r["length"] = int(length_ms)
            out.append(r)
    return out


def fetch_deezer(title, artist_hint=""):
    """查 Deezer 公开目录（免费、无需钥匙，约 50 次/5 秒）。只发歌名。"""
    q = f"{artist_hint} {title}".strip()
    url = "https://api.deezer.com/search/track?" + urllib.parse.urlencode(
        {"q": q, "limit": 25})
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.load(resp)
    return _as_recordings(
        (d.get("title"), (d.get("artist") or {}).get("name"),
         (d.get("duration") or 0) * 1000)
        for d in data.get("data", []))


def fetch_itunes(title, artist_hint=""):
    """查 iTunes Search（免费、无需钥匙，约 20 次/分钟）。只发歌名。"""
    term = f"{artist_hint} {title}".strip()
    url = "https://itunes.apple.com/search?" + urllib.parse.urlencode(
        {"term": term, "media": "music", "entity": "song", "limit": 25})
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.load(resp)
    return _as_recordings(
        (d.get("trackName"), d.get("artistName"), d.get("trackTimeMillis"))
        for d in data.get("results", []))


# 识别源链：MusicBrainz 查不到/分不清时，依次问 Deezer、iTunes。
# (名字, 查询函数, 两次查询最小间隔秒)
SOURCES = [("MusicBrainz", fetch_recordings, MIN_INTERVAL),
           ("Deezer", fetch_deezer, 0.2),
           ("iTunes", fetch_itunes, 3.1)]


def judge(title, artist_hint, recordings, duration_s=None):
    """从查询结果判组合。返回 (组合或'', 把握, 依据)。
    把握: '认准' / '待确认'。待确认的一律不动。"""
    exact = [r for r in recordings if _norm(r.get("title")) == _norm(title)]
    if duration_s and exact:
        # 重名歌靠时长分：包里歌曲时长对上（±3秒）的才算候选
        near = [r for r in exact if r.get("length")
                and abs(r["length"] / 1000 - duration_s) <= 3]
        if near:
            exact = near
    pool = exact or recordings
    artists = {}
    for r in pool:
        for credit in r.get("artist-credit", []):
            artist_obj = credit.get("artist") or {}
            # 显示名优先用署名写法（多为英文），同时把艺人名/排序名
            # 都登记为别名：T-ARA 在库里可能是 티아라，靠别名才对得上
            display = credit.get("name") or artist_obj.get("name")
            if not display:
                continue
            for alias in (credit.get("name"), artist_obj.get("name"),
                          artist_obj.get("sort-name")):
                if alias:
                    artists.setdefault(_norm(alias), display)
    if not artists:
        return "", "待确认", "MusicBrainz 没查到这首歌，先不动"
    if artist_hint:
        hit = artists.get(_norm(artist_hint))
        if hit:
            return hit, "认准", f"歌名对上，组合与包名线索一致（{hit}）"
        return "", "待确认", "查到的组合与包名线索对不上，先不动"
    unique = list(dict.fromkeys(artists.values()))
    if len(unique) == 1:
        name = unique[0]
        if exact:
            return name, "认准", f"歌名精确对上，只有一个组合（{name}）"
        return "", "待确认", "歌名没精确对上，先不动"
    names = "、".join(unique[:15])
    return "", "待确认", f"同名歌有多个组合（{names}），分不清，先不动"


class Recognizer:
    def __init__(self, cache_path=CACHE_NAME, fetcher=None, sources=None,
                 sleep=time.sleep, clock=time.monotonic):
        self.cache_path = cache_path
        if sources is not None:
            self.sources = sources
        elif fetcher is not None:  # 测试注入单源
            self.sources = [("MusicBrainz", fetcher, MIN_INTERVAL)]
        else:
            self.sources = SOURCES
        self.sleep, self.clock = sleep, clock
        self._last_call = {}
        self._lock = threading.Lock()
        self.cache = {}
        if os.path.exists(cache_path):
            try:
                with open(cache_path, encoding="utf-8") as f:
                    self.cache = json.load(f)
            except (OSError, ValueError):
                self.cache = {}  # 缓存坏了就重查，不拿坏数据下结论

    def _save_cache(self):
        with self._lock:
            tmp = self.cache_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.cache, f, ensure_ascii=False)
            os.replace(tmp, self.cache_path)

    def recognize(self, title, artist_hint="", duration_s=None):
        """返回 (组合或'', 把握, 依据)。查不到/失败都待确认，绝不猜。"""
        title = (title or "").strip()
        if not title:
            return "", "待确认", "没有歌名线索，先不动"
        key = _norm(artist_hint) + "|" + _norm(title) + "|" + str(int(duration_s or 0))
        if key in self.cache:
            c = self.cache[key]
            return c["artist"], c["confidence"], c["basis"] + "（缓存）"
        artist, confidence, basis = "", "待确认", "没查到，先不动"
        failures = []
        all_recordings = []  # 三个网站候选合并去重，不重复列
        for name, fetcher, interval in self.sources:
            recordings = None
            for attempt, backoff in enumerate((0, 3, 8)):  # 限流退避重试
                if backoff:
                    self.sleep(backoff)
                with self._lock:
                    now = self.clock()
                    last = self._last_call.get(name, now - interval)
                    start = max(now, last + interval)
                    self._last_call[name] = start
                    wait = start - now
                if wait > 0:
                    self.sleep(wait)
                try:
                    recordings = fetcher(title, artist_hint)
                    break
                except urllib.error.HTTPError as exc:
                    if exc.code in (429, 503) and attempt < 2:
                        continue
                    failures.append(f"{name} HTTP {exc.code}")
                    break
                except Exception as exc:  # 断网/超时：换下一个源
                    failures.append(f"{name} {type(exc).__name__}")
                    break
            if recordings is None:
                continue
            all_recordings.extend(recordings)
            artist, confidence, basis = judge(
                title, artist_hint, all_recordings, duration_s)
            basis = f"{name}：{basis}"
            if confidence == "认准":
                break  # 认准就停，不再问后面的源
        if confidence != "认准" and failures and "没查到" in basis:
            basis = "联网查询失败（" + "、".join(failures) + \
                    "），先不动，下次扫描自动重试"
            return "", "待确认", basis  # 失败不缓存
        self.cache[key] = {"artist": artist, "confidence": confidence,
                           "basis": basis}
        self._save_cache()
        return artist, confidence, basis


def group_by_artist(rows):
    """rows: [{source, artist, confidence, basis}]。
    返回 (按组合分组的认准包, 待确认包)。分组供界面一键批准整批。"""
    groups, pending = {}, []
    for row in rows:
        if row["confidence"] == "认准" and row["artist"]:
            groups.setdefault(row["artist"], []).append(row)
        else:
            pending.append(row)
    return groups, pending


def main():
    ap = argparse.ArgumentParser(description="联网认组合（只预览，不动文件）")
    ap.add_argument("preview_csv", help="扫描器输出的预览清单 CSV")
    ap.add_argument("--out", default="认组合预览.csv")
    ap.add_argument("--cache", default=CACHE_NAME)
    args = ap.parse_args()

    recognizer = Recognizer(cache_path=args.cache)
    rows = []
    with open(args.preview_csv, encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            if row.get("类型") != "完整包":
                continue
            artist, confidence, basis = recognizer.recognize(
                row.get("歌名线索", ""), row.get("组合线索", ""))
            rows.append({"source": row.get("路径", ""), "artist": artist,
                         "confidence": confidence, "basis": basis,
                         "title": row.get("歌名线索", "")})
    groups, pending = group_by_artist(rows)
    with open(args.out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["组合", "歌名", "路径", "把握", "依据"])
        for artist in sorted(groups):
            for r in groups[artist]:
                w.writerow([artist, r["title"], r["source"], "认准", r["basis"]])
        for r in pending:
            w.writerow(["", r["title"], r["source"], "待确认", r["basis"]])
    sure = sum(len(v) for v in groups.values())
    print(f"认准 {sure} 个包（{len(groups)} 个组合，可成批批准）| "
          f"待确认 {len(pending)} 个（原地不动）")
    print("（只联网发了歌名，没有移动、改名或删除任何文件）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
