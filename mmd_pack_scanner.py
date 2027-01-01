#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MMD 动作包扫描器 v2（只预览，绝不移动/改名/删除任何文件）

规矩（用户 2026-12-31 拍板）:
- 只移动文件夹: 文件夹里面同时有歌曲和 .vmd, 它就是完整包, 整包搬。
- 按组合整理; 没找到组合的先不要动, 原地保留待确认。
- 散装 .vmd 和压缩包只列清单, 不处理、不自动解压。
- 整理必须可撤销 (移动阶段另做清单, 本扫描器不移动任何东西)。

用法（Windows / Mac / Linux 都行，需要 Python 3）:
    python mmd_pack_scanner.py "D:\\MMD动作包"
    python mmd_pack_scanner.py "D:\\MMD动作包" --out 预览清单.csv

输出 CSV 三类行:
- 完整包: 有歌曲+.vmd 的文件夹, 带组合/歌名线索和依据, 等联网核对。
- 散装动作: 有 .vmd 没歌曲的文件夹, 只报告, 不动。
- 压缩包: .zip/.rar/.7z, 只报告, 不解压。
"""
import argparse
import csv
import os
import re
import sys

AUDIO_EXT = {".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aac"}
MOTION_EXT = {".vmd"}
MODEL_EXT = {".pmx", ".pmd"}
ARCHIVE_EXT = {".zip", ".rar", ".7z"}
# 包内分好类的子文件夹名: 歌曲/动作分开放时也算同一个包
SUBDIR_HINTS = {"motion", "camera", "music", "song", "audio",
                "动作", "摄像头", "镜头", "音乐", "歌曲", "模型"}


def scan_dir(path):
    """看一个文件夹自己和包内分类子文件夹里有什么。"""
    audio, motion, models, archives, loose_files = [], [], [], [], []
    hint_subdirs, subdirs = [], []
    try:
        entries = list(os.scandir(path))
    except OSError:
        return None
    for e in entries:
        if e.is_file():
            ext = os.path.splitext(e.name)[1].lower()
            if ext in AUDIO_EXT:
                audio.append(e.path)
            elif ext in MOTION_EXT:
                motion.append(e.path)
            elif ext in MODEL_EXT:
                models.append(e.path)
            elif ext in ARCHIVE_EXT:
                archives.append(e.path)
            else:
                loose_files.append(e.path)
        elif e.is_dir():
            subdirs.append(e.path)
            if e.name.lower() in SUBDIR_HINTS:
                hint_subdirs.append(e.name)
                try:
                    for sub in os.scandir(e.path):
                        if not sub.is_file():
                            continue
                        ext = os.path.splitext(sub.name)[1].lower()
                        if ext in AUDIO_EXT:
                            audio.append(sub.path)
                        elif ext in MOTION_EXT:
                            motion.append(sub.path)
                        elif ext in MODEL_EXT:
                            models.append(sub.path)
                except OSError:
                    pass
    return {"audio": audio, "motion": motion, "models": models,
            "archives": archives, "hints": hint_subdirs, "subdirs": subdirs}


def _norm_title(name):
    s = os.path.splitext(os.path.basename(name))[0].lower()
    s = re.sub(r"\(.*?\)|【.*?】", "", s)
    s = re.sub(r"\b(short|full|ver|version|inst|instrumental|offvocal|cut|edit|remix)\b", "", s)
    s = re.sub(r"伴奏|完整版|短版|加长版", "", s)
    return re.sub(r"[\s\-_·.]+", "", s)


def _same_song_variants(audio_paths):
    """多份音频是不是同一首歌的不同版本: 归一化歌名互相包含就算。"""
    titles = [_norm_title(p) for p in audio_paths]
    titles = [t for t in titles if t]
    if len(titles) < 2:
        return False
    base = min(titles, key=len)
    return all(base in t or t in base for t in titles)


def _subdir_has_pack(info):
    """子文件夹里有没有别的完整包 (有则这一层是合集层)。"""
    for sub in info["subdirs"]:
        if os.path.basename(sub).lower() in SUBDIR_HINTS:
            continue
        sub_info = scan_dir(sub)
        if sub_info and sub_info["motion"] and sub_info["audio"]:
            return True
    return False


def is_pack(path, info):
    """文件夹里同时有歌曲和 .vmd = 完整动作包。
    多份音频也可能是同一首歌的不同版本 (名字/时长不同), 那仍是真包。
    但多首不同的歌散放一层 (如 Motion\\dance), 或子文件夹里还有别的包,
    就是合集层: 这一层不动, 继续往子文件夹找。"""
    if not info or not info["motion"] or not info["audio"]:
        return False
    if len(info["audio"]) == 1:
        return True
    if _subdir_has_pack(info):
        return False
    return _same_song_variants(info["audio"])


def wrapper_info(pack_path):
    """套娃层: 父文件夹只装这一个包、没有其他文件时, 记录父层名字
    (里面可能有 by 作者 等信息, 移动时不能丢)。"""
    parent = os.path.dirname(pack_path.rstrip(os.sep))
    if not parent:
        return ""
    try:
        entries = list(os.scandir(parent))
    except OSError:
        return ""
    dirs = [e for e in entries if e.is_dir()]
    files = [e for e in entries if e.is_file()]
    if len(dirs) == 1 and not files:
        return os.path.basename(parent)
    return ""


def parse_clue(pack_path, info):
    """从包名/歌曲名/父文件夹拆组合与歌名线索。只当线索, 不下结论。
    返回 (组合线索, 歌名线索, 依据说明)。"""
    folder = os.path.basename(pack_path.rstrip(os.sep))
    parent = os.path.basename(os.path.dirname(pack_path.rstrip(os.sep)))
    audio_name = ""
    if len(info["audio"]) == 1:
        audio_name = os.path.splitext(os.path.basename(info["audio"][0]))[0]

    def split_artist_title(name):
        # 去掉编号【197】、版本后缀 (Queendom ver.)/(Full)、by 作者
        s = re.sub(r"^【\d+】", "", name).strip()
        s = re.sub(r"^\d{6,8}[\s_-]+", "", s).strip()  # 日期前缀 211121
        s = re.sub(r"\s*\(.*?\)\s*$", "", s).strip()
        s = re.sub(r"\s+by\s+.+$", "", s, flags=re.I).strip()
        s = re.sub(r"\d+p$", "", s).strip()  # 作者标记 Shake It1p / Next Level4p
        if " - " in s:
            a, t = s.split(" - ", 1)
            return re.sub(r"\s*\(.*?\)\s*$", "", a).strip(), t.strip()
        if "-" in s and not re.search(r"[\u4e00-\u9fff]", s.split("-")[0]):
            a, t = s.split("-", 1)
            if a.strip() and t.strip():
                return re.sub(r"\s*\(.*?\)\s*$", "", a).strip(), t.strip()
        return "", s

    # 作者线索: 括号里的 Motion/by 作者、编舞、作者ID, 单独保留不剥掉
    author = ""
    m = re.search(r"\(\s*(?:motion\s+|by\s+)([^)]+)\)", folder, flags=re.I)
    if m:
        author = m.group(1).strip()
    else:
        m = re.search(r"by\s*([^\s()【】]+)", folder, flags=re.I)
        if m:
            author = m.group(1).strip()

    clues = []
    if author:
        clues.append(f"作者:{author}")
    artist, title = split_artist_title(folder)
    if audio_name.lower() in {"music", "song", "audio", "track", "bgm"}:
        clues.append("歌曲是通用名, 靠文件夹名和指纹认歌")
        audio_name = ""
    if artist:
        clues.append("包名含组合-歌名")
    if audio_name:
        a2, t2 = split_artist_title(audio_name)
        if a2 and not artist:
            artist, title = a2, t2
            clues.append("歌曲名含组合-歌名")
        elif a2 and a2.lower().replace(" ", "") == artist.lower().replace(" ", ""):
            clues.append("歌曲名与包名组合一致")
    if artist and parent and parent.lower().replace(" ", "") == artist.lower().replace(" ", ""):
        clues.append("父文件夹就是组合名")
    if not artist:
        clues.append("没写组合, 需联网认歌")
    return artist, title, ";".join(clues)


def find_all(root):
    """逐层找。找到完整包就不再往里拆; 散装和压缩包只记录。"""
    packs, loose, archives = [], [], []
    stack = [root]
    while stack:
        path = stack.pop()
        info = scan_dir(path)
        if info is None:
            continue
        if is_pack(path, info):
            packs.append((path, info))
            continue  # 包内不再拆, 子文件夹原样跟整包走
        if info["motion"] and not info["audio"]:
            loose.append((path, info, "散装动作"))  # 散装 .vmd, 只报告不动
        elif info["motion"] and len(info["audio"]) > 1:
            # 多首歌+vmd 散放在一层 = 合集层, 不是一个包, 这一层不动
            loose.append((path, info, "合集层"))
        for arc in info["archives"]:
            archives.append(arc)  # 压缩包只报告, 不解压
        # 所有子文件夹都继续找: 名叫 Motion 的也可能是分类层
        # (如 H舞蹈动作\\Motion\\dance), 不能跳过。真包已在上面停住, 不会拆包。
        for sub in info["subdirs"]:
            stack.append(sub)
    packs.sort(key=lambda x: x[0].lower())
    loose.sort(key=lambda x: x[0].lower())
    archives.sort(key=lambda x: x.lower())
    return packs, loose, archives


def main():
    ap = argparse.ArgumentParser(description="MMD 动作包扫描器 v2（只预览，不动文件）")
    ap.add_argument("root", help="要扫描的文件夹路径, 如 D:\\MMD动作包")
    ap.add_argument("--out", default="mmd_预览清单.csv", help="预览表文件名")
    args = ap.parse_args()

    if not os.path.isdir(args.root):
        print(f"找不到这个文件夹: {args.root}")
        return 1

    packs, loose, archives = find_all(args.root)
    print(f"扫完 {args.root}")
    print(f"完整包 {len(packs)} 个 | 散装动作文件夹 {len(loose)} 个 | 压缩包 {len(archives)} 个")
    print("（只读扫描，没有移动、改名或删除任何文件）\n")

    with open(args.out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["类型", "路径", "组合线索", "歌名线索", "依据",
                    "歌曲数", "vmd数", "套娃外层(保留作者信息)", "状态"])
        for path, info in packs:
            artist, title, why = parse_clue(path, info)
            if artist and len(info["audio"]) > 1:
                status = "可识别:同歌多版本, 等联网核对组合"
            elif artist:
                status = "可识别:等联网核对组合"
            else:
                status = "待确认:没找到组合, 先不动"
            w.writerow(["完整包", path, artist, title, why,
                        len(info["audio"]), len(info["motion"]),
                        wrapper_info(path), status])
            print(f"[完整包] {artist or '?'} - {title} | 歌{len(info['audio'])} vmd{len(info['motion'])} | {status}")
            print(f"         {path}")
        for path, info, kind in loose:
            why = "有vmd没歌曲" if kind == "散装动作" else "多首歌+vmd散放一层, 不是一个包"
            w.writerow([kind, path, "", "", why,
                        len(info["audio"]), len(info["motion"]), "", "这一层不动, 子文件夹继续找"])
            print(f"[{kind}] {path} | 歌{len(info['audio'])} vmd{len(info['motion'])} | 这一层不动")
        for arc in archives:
            w.writerow(["压缩包", arc, "", "", "未解压",
                        "", "", "", "只列清单, 不解压"])
            print(f"[压缩包] {arc} | 只列清单, 不解压")

    print(f"\n预览表已写到: {os.path.abspath(args.out)}")
    print("下一步: 看表里组合认得准不准, 再接联网核对, 最后才谈移动(带撤销清单)。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
