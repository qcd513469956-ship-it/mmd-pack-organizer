#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MMD 动作包移动/撤销模块（2027-01-01 上午补齐，未打包、未碰真实文件）

安全规矩（按《MMD整理工具规矩定版》）：
- 只搬已认出组合的完整包文件夹本身；没组合的一律跳过、原地不动。
- 目标：<已整理根>/<组合>/<原包文件夹名>，包名不改；同名加 (1)(2)，绝不覆盖。
- 账本先写成功才许移动：账本 JSON 存在已整理根目录，不随包移动；
  每条记原始完整路径、新路径、组合、依据、时间、状态。
- 撤销：单个或整批（逆序）按原始路径退回；原位置已有东西、或新位置找不到包时
  停下报告，绝不覆盖、绝不猜。搬空的旧空壳不删。
"""
import json
import os
import shutil
import time
import tempfile
import uuid
from datetime import datetime

LEDGER_NAME = "MMD整理账本.json"


def _is_within(path, root):
    path, root = os.path.abspath(path), os.path.abspath(root)
    return path == root or path.startswith(root + os.sep)


def _free_dest(dest_dir, name, taken):
    cand, i = os.path.join(dest_dir, name), 1
    while cand.lower() in taken or os.path.exists(cand):
        cand = os.path.join(dest_dir, f"{name} ({i})")
        i += 1
    taken.add(cand.lower())
    return cand


def build_plan(packs, dest_root):
    """packs: [{source, artist, basis}]。返回 (计划, 跳过清单)。
    计划只含认出组合、源存在、且不在已整理根里的包。"""
    plan, skipped, taken = [], [], set()
    for p in packs:
        src = os.path.abspath(p["source"])
        artist = (p.get("artist") or "").strip()
        if not artist:
            skipped.append((src, "没找到组合，先不动"))
            continue
        if not os.path.isdir(src):
            skipped.append((src, "源文件夹不存在"))
            continue
        if _is_within(src, dest_root):
            skipped.append((src, "已在已整理目录里，不重复搬"))
            continue
        dest = _free_dest(os.path.join(dest_root, artist),
                           os.path.basename(src), taken)
        if _is_within(dest, src):
            skipped.append((src, "目标在源文件夹里面，拒绝"))
            continue
        plan.append({"id": uuid.uuid4().hex[:12], "original": src,
                     "destination": dest, "artist": artist,
                     "basis": p.get("basis", ""), "status": "planned",
                     "moved_at": time.strftime("%Y-%m-%d %H:%M"),
                     "time": datetime.now().isoformat(timespec="seconds")})
    return plan, skipped


def _ledger_path(dest_root):
    return os.path.join(dest_root, LEDGER_NAME)


def load_ledger(dest_root):
    path = _ledger_path(dest_root)
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_ledger(dest_root, entries):
    """原子写账本：先写临时文件再替换，写失败抛错、调用方不得移动。"""
    os.makedirs(dest_root, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dest_root, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(entries, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, _ledger_path(dest_root))
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def execute_plan(plan, dest_root):
    """账本落盘成功后才逐个移动；每个搬完立刻更新状态。
    返回 (成功条目, 失败[(条目, 原因)])。失败的不重试、不覆盖。"""
    entries = load_ledger(dest_root)
    entries.extend(plan)
    save_ledger(dest_root, entries)  # 写不成功就抛错，一个都不搬
    by_id = {e["id"]: e for e in entries}
    done, failed = [], []
    for item in plan:
        entry = by_id[item["id"]]
        try:
            if os.path.exists(entry["destination"]):
                raise FileExistsError("目标位置已有东西，不覆盖")
            os.makedirs(os.path.dirname(entry["destination"]), exist_ok=True)
            shutil.move(entry["original"], entry["destination"])
            entry["status"] = "moved"
            entry["moved_time"] = datetime.now().isoformat(timespec="seconds")
            save_ledger(dest_root, entries)
            done.append(entry)
        except Exception as exc:  # 单个失败不连累其余，状态留在账本里可查
            entry["status"] = "failed"
            entry["error"] = str(exc)
            save_ledger(dest_root, entries)
            failed.append((entry, str(exc)))
    return done, failed


def undo(dest_root, entry_ids=None):
    """按账本退回：entry_ids 为空=整批逆序退回所有已搬的；
    给定 id=只退那几个。原位置被占/包找不到时报告并跳过，绝不覆盖。"""
    entries = load_ledger(dest_root)
    targets = [e for e in entries
               if e["status"] in ("moved", "planned")
               and (entry_ids is None or e["id"] in entry_ids)]
    done, problems = [], []
    for entry in reversed(targets):
        src, back = entry["destination"], entry["original"]
        if not os.path.isdir(src):
            if entry["status"] == "planned" and os.path.isdir(back):
                continue  # 计划了但没搬成，原地还在，无事发生
            problems.append((entry, "新位置找不到这个包，可能被手动改名/搬走，不猜"))
            continue
        if os.path.exists(back):
            problems.append((entry, "原始位置已有东西，不覆盖，请先看一眼"))
            continue
        os.makedirs(os.path.dirname(back), exist_ok=True)
        shutil.move(src, back)
        entry["status"] = "undone"
        entry["undone_time"] = datetime.now().isoformat(timespec="seconds")
        save_ledger(dest_root, entries)
        done.append(entry)
    return done, problems
