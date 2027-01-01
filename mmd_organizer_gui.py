#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MMD 动作包整理工具 — 选择界面（tkinter 标准库，打包双击程序用）

流程（按《MMD整理工具规矩定版》）：
1. 选来源：列出扫描根里面的来源包文件夹，默认一个都不勾，
   整理哪个由用户勾，一个一个处理，处理过的标记号。
2. 预览批准：扫描选中来源 → 分级认组合（多线索一致直接认准；
   其余联网 MusicBrainz 核对，只发歌名）→ 按组合成批预览，
   认准的默认勾选、待确认的不勾也不能勾，用户点头才移动。
3. 账本撤销：账本在已整理根目录，单个或整批按原始位置退回。

移动/撤销走 mmd_pack_mover（账本先行、绝不覆盖），
认组合走 mmd_artist_recognizer，扫描走 mmd_pack_scanner。
"""
import json
import os
import re
import threading

import mmd_artist_recognizer as rec
import mmd_pack_mover as mover
import mmd_pack_scanner as scanner

DEFAULT_ROOT = r"D:\MMD动作包"
DEFAULT_DEST = r"D:\MMD已整理"
PROGRESS_NAME = "MMD整理进度.json"
STRONG_CLUES = ("父文件夹就是组合名", "歌曲名与包名组合一致")


# ---------- 纯逻辑（可测，不碰界面） ----------

def list_sources(root):
    """列出扫描根里面的来源包文件夹（只列一层）。不存在返回空。"""
    if not os.path.isdir(root):
        return []
    out = []
    for e in sorted(os.scandir(root), key=lambda x: x.name.lower()):
        if e.is_dir():
            out.append(e.path)
    return out


def load_progress(dest_root):
    path = os.path.join(dest_root, PROGRESS_NAME)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def mark_processed(dest_root, source, summary):
    progress = load_progress(dest_root)
    progress[os.path.abspath(source)] = summary
    os.makedirs(dest_root, exist_ok=True)
    tmp = os.path.join(dest_root, PROGRESS_NAME + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(progress, f, ensure_ascii=False, indent=2)
    os.replace(tmp, os.path.join(dest_root, PROGRESS_NAME))
    return progress


def classify_pack(path, info, recognizer=None):
    """一个完整包分级。返回 dict: source/artist/title/confidence/basis。
    多线索一致=认准（不用联网）；其余有 recognizer 才联网核对，
    没有就待确认。待确认的一律不动。"""
    artist, title, why = scanner.parse_clue(path, info)
    row = {"source": path, "artist": artist, "title": title,
           "confidence": "待确认", "basis": why}
    if artist and any(c in why for c in STRONG_CLUES):
        row["confidence"] = "认准"
        row["basis"] = why + "（多线索一致）"
        return row
    if artist:
        # 包名/歌曲名已写明组合：直接认准不联网，预览里用户可取消勾选。
        # 联网只留给没写组合的包，速度快一大截，也少撞限流。
        row["confidence"] = "认准"
        row["basis"] = why + "（已写明组合，未联网核对）"
        return row
    if recognizer is not None and title:
        duration_s = None
        for p in info.get("audio", []):
            if p.lower().endswith(".wav"):
                try:
                    import wave
                    with wave.open(p) as w:
                        duration_s = w.getnframes() / w.getframerate()
                    break
                except Exception:
                    pass
        a, conf, basis = recognizer.recognize(title, artist, duration_s)
        row.update(artist=a or artist, confidence=conf,
                   basis=f"{why}；联网：{basis}")
        if conf != "认准":
            row["artist"] = artist  # 线索保留展示，但把握不够不动
    return row


def scan_sources(sources, recognizer=None, on_progress=None):
    """逐个来源扫描（一个一个来）。返回 (rows, loose_count, archive_count)。
    rows 只含完整包；散装/合集层/压缩包只计数报告、不进移动预览。"""
    rows, loose_n, arc_n = [], 0, 0
    for src in sources:
        packs, loose, archives = scanner.find_all(src)
        loose_n += len(loose)
        arc_n += len(archives)
        # 并行认组合：联网等待互相重叠，不一个一个排队。
        # 各网站自己的限流间隔在 recognizer 里仍然守住。
        from concurrent.futures import ThreadPoolExecutor, as_completed
        done = [None] * len(packs)
        with ThreadPoolExecutor(max_workers=8) as pool:
            futs = {pool.submit(classify_pack, p, i, recognizer): n
                    for n, (p, i) in enumerate(packs)}
            finished = 0
            for fut in as_completed(futs):
                done[futs[fut]] = fut.result()
                finished += 1
                if on_progress:
                    on_progress(finished, packs[futs[fut]][0])
        rows.extend(done)
    return rows, loose_n, arc_n


def parse_candidates(basis):
    """从依据里拆出候选组合名（同名歌多个组合时列的那串）。"""
    import re
    m = re.search(r"多个组合（([^）]+)）", basis or "")
    if not m:
        return []
    return [c.strip() for c in m.group(1).split("、") if c.strip()]


def group_ledger(entries):
    """账本按组合分组（几千条也不刷屏）：返回 [(组合, [条目...]), ...]，
    组内新搬的在前，组按最近一次搬动排序。"""
    groups = {}
    for e in entries:
        groups.setdefault(e.get("artist") or "（无组合）", []).append(e)
    out = []
    for artist, items in groups.items():
        items = sorted(items, key=lambda e: e.get("moved_at", ""),
                       reverse=True)
        out.append((artist, items))
    out.sort(key=lambda g: g[1][0].get("moved_at", ""), reverse=True)
    return out


def normalize_artist(name, existing):
    """手动填的组合名对齐已有写法：去首尾空格，大小写/空格差异
    对上已有组合就用已有写法，不新开一个文件夹。"""
    name = " ".join((name or "").split())
    if not name:
        return name
    def key(s):
        return re.sub(r"[\s\-_.·'’]+", "", s.lower())
    for e in existing:
        if key(e) == key(name):
            return e
    return name


def unify_artists(rows, existing):
    """同一组合不同写法统一：先对齐已整理里的已有文件夹，
    批次内 tara 与 T-ARA 并存时，优先联网认出的标准写法。"""
    def key(s):
        return re.sub(r"[\s\-_.·'’]+", "", (s or "").lower())
    canon = {}
    for e in existing:
        canon.setdefault(key(e), e)
    for r in rows:  # 联网认出的写法先登记为标准
        if r["artist"] and any(s in r["basis"] for s in
                               ("MusicBrainz", "Deezer", "iTunes")):
            canon.setdefault(key(r["artist"]), r["artist"])
    for r in rows:
        if r["artist"]:
            r["artist"] = canon.get(key(r["artist"]), r["artist"])
    return rows


def assign_artist(rows, source, artist):
    """用户手动指定组合（同名歌多个组合时）。指定后算认准，
    依据标明手动指定，账本里能查。返回改过的行或 None。"""
    artist = (artist or "").strip()
    if not artist:
        return None
    for r in rows:
        if r["source"] == source:
            r["artist"] = artist
            r["confidence"] = "认准"
            r["basis"] = r["basis"] + f"；用户手动指定组合（{artist}）"
            return r
    return None


def approved_packs(rows, checked_sources):
    """用户勾选且认准的包才进移动计划；待确认的勾了也不搬。"""
    return [{"source": r["source"], "artist": r["artist"],
             "basis": r["basis"]}
            for r in rows
            if r["source"] in checked_sources
            and r["confidence"] == "认准" and r["artist"]]


# ---------- 界面 ----------

def main():
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root_win = tk.Tk()
    root_win.title("MMD 动作包整理")
    root_win.geometry("980x640")

    state = {"rows": [], "sources": []}

    top = ttk.Frame(root_win, padding=8)
    top.pack(fill="x")
    ttk.Label(top, text="扫描根：").grid(row=0, column=0, sticky="w")
    root_var = tk.StringVar(value=DEFAULT_ROOT)
    ttk.Entry(top, textvariable=root_var, width=52).grid(row=0, column=1)
    ttk.Button(top, text="选择…",
               command=lambda: root_var.set(
                   filedialog.askdirectory() or root_var.get())
               ).grid(row=0, column=2)
    ttk.Label(top, text="已整理到：").grid(row=1, column=0, sticky="w")
    dest_var = tk.StringVar(value=DEFAULT_DEST)
    ttk.Entry(top, textvariable=dest_var, width=52).grid(row=1, column=1)
    ttk.Button(top, text="选择…",
               command=lambda: dest_var.set(
                   filedialog.askdirectory() or dest_var.get())
               ).grid(row=1, column=2)
    online_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(top, text="联网认组合（只发歌名到 MusicBrainz）",
                    variable=online_var).grid(row=0, column=3, padx=12)

    status = tk.StringVar(value="先点「列出里面的文件夹」，勾哪个整理哪个。")
    ttk.Label(root_win, textvariable=status, padding=(8, 2)).pack(fill="x")

    tabs = ttk.Notebook(root_win)
    tabs.pack(fill="both", expand=True, padx=8, pady=4)

    # 页1：选来源
    page1 = ttk.Frame(tabs)
    tabs.add(page1, text="1 选来源文件夹")
    src_tree = ttk.Treeview(page1, columns=("name", "done"),
                            show="headings", height=18)
    src_tree.heading("name", text="来源包（点一下勾选/取消，默认不勾）")
    src_tree.heading("done", text="状态")
    src_tree.column("name", width=760)
    src_tree.column("done", width=140)
    src_tree.pack(fill="both", expand=True)

    def refresh_sources():
        src_tree.delete(*src_tree.get_children())
        progress = load_progress(dest_var.get())
        state["sources"] = list_sources(root_var.get())
        for p in state["sources"]:
            done = "已处理" if os.path.abspath(p) in progress else ""
            src_tree.insert("", "end", iid=p,
                            values=(f"☐ {os.path.basename(p)}", done))
        status.set(f"共 {len(state['sources'])} 个来源包，勾哪个整理哪个，"
                   "一个一个来。")

    def toggle_source(event):
        item = src_tree.identify_row(event.y)
        if not item:
            return
        name, done = src_tree.item(item, "values")
        mark = "☑" if name.startswith("☐") else "☐"
        src_tree.item(item, values=(mark + name[1:], done))

    src_tree.bind("<Button-1>", toggle_source)

    def checked_sources():
        return [iid for iid in src_tree.get_children()
                if src_tree.item(iid, "values")[0].startswith("☑")]

    # 页2：预览批准
    page2 = ttk.Frame(tabs)
    tabs.add(page2, text="2 预览批准")
    prev_tree = ttk.Treeview(
        page2, columns=("artist", "title", "conf", "basis"),
        show="headings", height=18)
    for col, text, w in (("artist", "组合", 160), ("title", "歌名/包", 300),
                         ("conf", "把握", 80), ("basis", "依据", 400)):
        prev_tree.heading(col, text=text)
        prev_tree.column(col, width=w)
    prev_tree.pack(fill="both", expand=True)

    def toggle_preview(event):
        item = prev_tree.identify_row(event.y)
        if not item:
            return
        vals = list(prev_tree.item(item, "values"))
        if vals[2] != "认准":
            status.set("待确认的包不能勾，原地不动。")
            return
        vals[1] = ("☐" if vals[1].startswith("☑") else "☑") + vals[1][1:]
        prev_tree.item(item, values=vals)

    prev_tree.bind("<Button-1>", toggle_preview)

    def manual_assign(event):
        item = prev_tree.identify_row(event.y)
        if not item:
            return
        row = next((r for r in state["rows"] if r["source"] == item), None)
        if row is None:
            return
        # 候选列表点选 + 自由填写，两个都要
        dlg = tk.Toplevel(root_win)
        dlg.title("手动指定组合")
        dlg.transient(root_win)
        dlg.grab_set()
        ttk.Label(dlg, text=f"{os.path.basename(item)}\n依据：{row['basis']}",
                  wraplength=420).pack(padx=10, pady=8, anchor="w")
        cands = parse_candidates(row["basis"])
        # 你已整理里有的组合排前面，大概率是它
        dest0 = dest_var.get()
        have = set(os.listdir(dest0)) if os.path.isdir(dest0) else set()
        cands.sort(key=lambda c: c not in have)
        listbox = None
        if cands:
            ttk.Label(dlg, text="候选组合，点一个：").pack(
                padx=10, anchor="w")
            listbox = tk.Listbox(dlg, height=min(len(cands), 8), width=40)
            for c in cands:
                listbox.insert("end", c)
            listbox.pack(padx=10, pady=4, fill="x")
        ttk.Label(dlg, text="或自己填组合名（可从已有组合里选）：").pack(
            padx=10, anchor="w")
        existing = set()
        dest = dest_var.get()
        if os.path.isdir(dest):
            existing.update(d for d in os.listdir(dest)
                            if os.path.isdir(os.path.join(dest, d)))
        existing.update(e["artist"] for e in mover.load_ledger(dest)
                        if e.get("artist"))
        existing.update(r["artist"] for r in state["rows"] if r["artist"])
        existing = sorted(existing)
        entry = ttk.Combobox(dlg, width=40, values=existing)
        entry.set(row["artist"])
        entry.pack(padx=10, pady=4, fill="x")

        def filter_values(_event=None):
            # 组合再多也不怕：打几个字母，下拉只剩包含的
            q = entry.get().strip().lower()
            entry["values"] = [e for e in existing
                               if q in e.lower()] if q else existing

        entry.bind("<KeyRelease>", filter_values)
        entry.focus_set()
        picked = {}

        def choose(_event=None):
            sel = listbox.curselection() if listbox else ()
            picked["artist"] = (listbox.get(sel[0]) if sel
                                else entry.get().strip())
            dlg.destroy()

        if listbox:
            listbox.bind("<Double-Button-1>", choose)
        entry.bind("<Return>", choose)
        btns = ttk.Frame(dlg)
        btns.pack(pady=8)
        ttk.Button(btns, text="就这个组合", command=choose).pack(
            side="left", padx=6)
        ttk.Button(btns, text="取消", command=dlg.destroy).pack(
            side="left", padx=6)
        root_win.wait_window(dlg)
        artist = " ".join(picked.get("artist", "").split())
        if assign_artist(state["rows"], item, artist):
            prev_tree.item(item, values=(
                row["artist"],
                f"☑ {os.path.basename(item)}",
                row["confidence"], row["basis"]))
            status.set(f"已手动指定 {os.path.basename(item)} → {row['artist']}，"
                       "已勾选，可批准移动。")

    prev_tree.bind("<Double-Button-1>", manual_assign)

    def do_scan():
        chosen = checked_sources()
        if not chosen:
            messagebox.showinfo("还没选", "先在第 1 页勾一个来源文件夹。")
            return
        status.set("扫描中…（只看目录，不动文件）")

        def work():
            recognizer = None
            if online_var.get():
                cache = os.path.join(dest_var.get(), rec.CACHE_NAME)
                os.makedirs(dest_var.get(), exist_ok=True)
                recognizer = rec.Recognizer(cache_path=cache)
            rows, loose_n, arc_n = scan_sources(
                chosen, recognizer,
                on_progress=lambda n, p: root_win.after(
                    0, status.set, f"已认 {n} 个包…"))
            state["rows"] = rows
            state["chosen"] = chosen

            def show():
                prev_tree.delete(*prev_tree.get_children())
                for r in sorted(rows, key=lambda x: (x["artist"], x["title"])):
                    mark = "☑" if r["confidence"] == "认准" else "☐"
                    prev_tree.insert(
                        "", "end", iid=r["source"],
                        values=(r["artist"] or "？",
                                f"{mark} {os.path.basename(r['source'])}",
                                r["confidence"], r["basis"]))
                sure = sum(1 for r in rows if r["confidence"] == "认准")
                status.set(f"完整包 {len(rows)} 个：认准 {sure} 个（已勾选，"
                           f"可成批批准），待确认 {len(rows) - sure} 个不动；"
                           f"散装/合集层 {loose_n} 处、压缩包 {arc_n} 个只报告。")
                tabs.select(page2)
            root_win.after(0, show)

        threading.Thread(target=work, daemon=True).start()

    def do_move():
        checked = {iid for iid in prev_tree.get_children()
                   if prev_tree.item(iid, "values")[1].startswith("☑")}
        packs = approved_packs(state["rows"], checked)
        if not packs:
            messagebox.showinfo("没有可搬的", "没有勾选认准的包。")
            return
        if not messagebox.askyesno(
                "确认移动",
                f"整包移动 {len(packs)} 个到\n{dest_var.get()}\\组合\\\n"
                "账本先记原始位置，搬错可撤销。继续？"):
            return
        plan, skipped = mover.build_plan(packs, dest_var.get())
        done, failed = mover.execute_plan(plan, dest_var.get())
        for src in state.get("chosen", []):
            mark_processed(dest_var.get(), src,
                           f"搬 {len(done)} 个，失败 {len(failed)} 个")
        status.set(f"搬完 {len(done)} 个，失败 {len(failed)} 个，"
                   f"跳过 {len(skipped)} 个。账本在已整理目录里。")
        refresh_sources()
        refresh_ledger()

    # 页3：账本撤销
    page3 = ttk.Frame(tabs)
    tabs.add(page3, text="3 账本撤销")
    search_var = tk.StringVar()
    srow = ttk.Frame(page3, padding=4)
    srow.pack(fill="x")
    ttk.Label(srow, text="搜组合或包名：").pack(side="left")
    ttk.Entry(srow, textvariable=search_var, width=30).pack(side="left")
    ttk.Button(srow, text="搜索",
               command=lambda: refresh_ledger()).pack(side="left", padx=4)
    led_tree = ttk.Treeview(
        page3, columns=("original", "status"),
        show="tree headings", height=18, selectmode="extended")
    led_tree.heading("#0", text="组合（点开看包）")
    led_tree.column("#0", width=220)
    for col, text, w in (("original", "原始位置", 620),
                         ("status", "状态", 100)):
        led_tree.heading(col, text=text)
        led_tree.column(col, width=w)
    led_tree.pack(fill="both", expand=True)
    ttk.Label(page3, text="多选撤销：按住 Ctrl 点，一个一个加选；"
              "按住 Shift 点，选一整段；选中组合组 = 组里全部。"
              "选好点底部「撤销选中的」。").pack(
        padx=8, pady=4, anchor="w")

    def refresh_ledger():
        led_tree.delete(*led_tree.get_children())
        q = search_var.get().strip().lower()
        entries = mover.load_ledger(dest_var.get())
        if q:
            entries = [e for e in entries
                       if q in (e.get("artist") or "").lower()
                       or q in e["original"].lower()]
        for artist, items in group_ledger(entries):
            moved = sum(1 for e in items if e["status"] == "moved")
            gid = led_tree.insert(
                "", "end", text=f"{artist}（{len(items)} 个包，"
                f"已搬 {moved}）", open=bool(q))
            for e in items:
                led_tree.insert(gid, "end", iid=e["id"],
                                text=os.path.basename(e["original"]),
                                values=(e["original"], e["status"]))

    def selected_ledger_ids():
        ids = set()
        for iid in led_tree.selection():
            children = led_tree.get_children(iid)
            if children:  # 选中组合组 = 组里全部
                ids.update(children)
            else:
                ids.add(iid)
        return ids

    def do_undo(ids=None):
        done, problems = mover.undo(dest_var.get(), ids)
        msg = f"退回 {len(done)} 个。"
        if problems:
            msg += "\n没退的：\n" + "\n".join(
                f"{e['original']}：{why}" for e, why in problems[:8])
        status.set(msg)
        refresh_ledger()

    bar = ttk.Frame(root_win, padding=8)
    bar.pack(fill="x")
    ttk.Button(bar, text="列出里面的文件夹",
               command=refresh_sources).pack(side="left", padx=4)
    ttk.Button(bar, text="扫描选中的来源",
               command=do_scan).pack(side="left", padx=4)
    ttk.Button(bar, text="批准并移动勾选的包",
               command=do_move).pack(side="left", padx=4)
    ttk.Button(bar, text="撤销选中的",
               command=lambda: do_undo(selected_ledger_ids())
               ).pack(side="left", padx=4)
    ttk.Button(bar, text="整批撤销",
               command=lambda: do_undo(None)).pack(side="left", padx=4)

    refresh_sources()
    refresh_ledger()
    root_win.mainloop()


if __name__ == "__main__":
    main()
