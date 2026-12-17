#!/usr/bin/env python3
"""Maintain the method index: notes -> 方法索引.json -> 方法汇总.md, and check it.

为什么要有这一层：每讲 md 里的方法是"本讲的"，而你要的"总的方法总结"必须能把
同一招在不同讲的用法合并、并且保留演变。合并规则不能靠记忆，所以放在一个结构化
文件里，由 LLM 裁决（prompts/02-方法登记.md），由本脚本负责机械部分：

    python index.py --root 课程 --ingest      # 把各讲里新出现的 M/F 条目收进 JSON
    python index.py --root 课程 --render      # JSON -> 方法汇总.md（只读渲染，别手改产物）
    python index.py --root 课程 --check       # 校验：重号、空字段、悬空引用、讲次不存在

一条方法的位置一律写成 `第NN讲 例N 00:07:40`（讲 + 例题 + 时间）。
字段：trick（当我要达成…时，想到这招）/ 动作 / 为什么 / 边界 / 证据。
JSON 字段见 templates/方法索引模板.json。
"""
import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

LECTURE_RE = re.compile(r"第(\d+)讲")
ID_RE = re.compile(r"^[MF](\d{2,3})$")
BLOCK_RE = re.compile(r"^###\s+([MF]\d{2,3})\s*(.*)$")
FIELD_RE = re.compile(
    r"^-\s*\*\*(trick|目的|触发|动作|为什么|边界|证据|依据|场景|顺序|最容易卡|他的提示)\*\*[：:]\s*(.*)$")
TAG_RE = re.compile(r"\[(原话|补充|外推)\]")
TIME_RE = re.compile(r"(\d{1,2}):(\d{2})(?::(\d{2}))?")
VIDEO_RE = re.compile(r"\bv(\d+)\b")
EXAMPLE_RE = re.compile(r"例\s*(\d+)")
LECTURE_TAG_RE = re.compile(r"第\s*(\d+)\s*讲")
QUOTE_RE = re.compile(r"[“\"『]([^”\"』]{2,120})[”\"』]")

# 旧标签 → 规范字段（trick = 目的 + 触发合并；场景 也归 trick）
FIELD_MAP = {
    "trick": "trick", "目的": "trick", "触发": "trick", "场景": "trick",
    "动作": "action", "为什么": "why", "边界": "bounds",
    "顺序": "order", "最容易卡": "pitfall", "他的提示": "hint",
    "证据": "evidence", "依据": "evidence",
}
CANON_RE_LABEL = {"trick": "trick", "action": "动作", "why": "为什么", "bounds": "边界",
                  "order": "顺序", "pitfall": "最容易卡", "hint": "他的提示"}

EXCLUDE = {"方法汇总.md", "总览.md", "交付报告.md", "校验报告.md", "素材清单.md",
           "待确认.md", "方法索引.json"}


# --------------------------------------------------------------------------- io

def lecture_files(root: Path) -> dict[str, Path]:
    """{'第01讲': path}"""
    found: dict[str, Path] = {}
    for p in sorted(root.glob("*.md")):
        if p.name in EXCLUDE:
            continue
        m = LECTURE_RE.search(p.name)
        if m:
            found[f"第{int(m.group(1)):02d}讲"] = p
    return found


def _migrate(data: dict) -> None:
    """把旧格式（purpose/trigger）迁到 trick，并补齐 appearances 字段。"""
    for m in data.get("methods", []):
        if "trick" not in m:
            parts = [m.pop(k, "") for k in ("purpose", "trigger")]
            m["trick"] = "；".join(p for p in parts if p)
        for a in m.get("appearances", []):
            a.setdefault("example", "")
            a.setdefault("time", "")
        for e in m.get("evidence", []):
            e.setdefault("example", "")
            e.setdefault("video", "")


def load_index(root: Path) -> dict:
    path = root / "方法索引.json"
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        _migrate(data)
        return data
    return {"course": root.name, "updated": "", "methods": []}


def save_index(root: Path, data: dict) -> None:
    data["updated"] = f"{datetime.now():%Y-%m-%d %H:%M}"
    (root / "方法索引.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _loc(d: dict) -> str:
    """第01讲 例1 v1 00:07:40 这种位置串。"""
    parts = [d.get("lecture", ""), d.get("example", "")]
    time = (f"{d.get('video')} " if d.get("video") else "") + (d.get("time") or "")
    if time.strip():
        parts.append(time.strip())
    return " ".join(p for p in parts if p).strip()


# ------------------------------------------------------------------------- parse

def parse_evidence(text: str) -> list[dict]:
    """从一行证据里拆出 标记/讲/例/视频/时间/原话；支持一行写多条。"""
    out: list[dict] = []
    for chunk in re.split(r"[；;]|(?=\[原话\])|(?=\[补充\])|(?=\[外推\])", text):
        chunk = chunk.strip()
        if not chunk:
            continue
        tag = TAG_RE.search(chunk)
        time_m = TIME_RE.search(chunk)
        quote_m = QUOTE_RE.search(chunk)
        vid_m = VIDEO_RE.search(chunk)
        ex_m = EXAMPLE_RE.search(chunk)
        lec_m = LECTURE_TAG_RE.search(chunk)
        if not tag and not time_m:
            continue
        out.append({
            "kind": tag.group(1) if tag else "",
            "lecture": f"第{int(lec_m.group(1)):02d}讲" if lec_m else "",
            "example": f"例{ex_m.group(1)}" if ex_m else "",
            "video": f"v{vid_m.group(1)}" if vid_m else "",
            "time": time_m.group(0) if time_m else "",
            "quote": quote_m.group(1) if quote_m else "",
        })
    return out


def parse_notes(root: Path) -> tuple[dict[str, list[dict]], dict[str, Path]]:
    """扫所有讲 md，把 ### Mxx / ### Fxx 块解析成 {编号: [出现在各讲的定义]}。"""
    blocks: dict[str, list[dict]] = {}
    lectures = lecture_files(root)
    for lid, path in lectures.items():
        lines = path.read_text(encoding="utf-8").splitlines()
        cur = None
        for line in lines:
            m = BLOCK_RE.match(line)
            if m:
                if cur:
                    blocks.setdefault(cur["id"], []).append(cur)
                name = m.group(2).strip().replace("`", "")
                name = TAG_RE.sub("", name)
                name = re.sub(r"[\[\]（）()]", " ", name).strip()
                cur = {"id": m.group(1), "name": name.strip(), "lecture": lid,
                       "fields": {}, "evidence": [], "_field": None}
                continue
            if cur is None:
                continue
            if line.startswith("### ") or line.startswith("## "):
                blocks.setdefault(cur["id"], []).append(cur)
                cur = None
                continue
            fm = FIELD_RE.match(line)
            if fm:
                key, value = FIELD_MAP[fm.group(1)], fm.group(2).strip()
                if key == "evidence":
                    cur["evidence"] += parse_evidence(value)
                    cur["_field"] = "evidence"
                else:
                    if key == "trick" and cur["fields"].get("trick"):
                        cur["fields"]["trick"] += "；" + value
                    else:
                        cur["fields"][key] = value
                    cur["_field"] = key
                continue
            if cur.get("_field") == "evidence" and line.strip().startswith("-"):
                cur["evidence"] += parse_evidence(line)
            elif cur.get("_field") in ("trick", "action", "why", "bounds", "order", "pitfall", "hint") and line.strip():
                k = cur["_field"]
                cur["fields"][k] = (cur["fields"].get(k, "") + " " + line.strip()).strip()
        if cur:
            blocks.setdefault(cur["id"], []).append(cur)
    return blocks, lectures


# ------------------------------------------------------------------------ ingest

def _entry_from_blocks(mid: str, entries: list[dict]) -> dict:
    first = sorted(entries, key=lambda e: e["lecture"])[0]
    evs = [dict(ev, lecture=ev.get("lecture") or e["lecture"])
           for e in entries for ev in e["evidence"]]
    tags = sorted({ev.get("kind") for ev in evs if ev.get("kind")})
    has_proof = any(t in ("原话", "补充") for t in tags)
    appearances = []
    for e in entries:
        ev0 = e["evidence"][0] if e["evidence"] else {}
        appearances.append({
            "lecture": e["lecture"],
            "example": ev0.get("example", ""),
            "video": ev0.get("video", ""),
            "time": ev0.get("time", ""),
            "scene": e["name"],
        })
    f = first["fields"]
    entry = {
        "id": mid,
        "kind": "framework" if mid.startswith("F") else "method",
        "name": first["name"] or "（待命名）",
        "status": "active" if has_proof else "candidate",
        "trick": f.get("trick", ""),
        "action": f.get("action", ""),
        "why": f.get("why", ""),
        "bounds": f.get("bounds", ""),
        "order": f.get("order", ""),
        "pitfall": f.get("pitfall", ""),
        "hint": f.get("hint", ""),
        "first": first["lecture"],
        "appearances": appearances,
        "evolution": [],
        "evidence": evs,
        "aliases": [],
        "notes": "" if tags else "（证据标记没解析到，检查笔记里的写法）",
    }
    return entry


def ingest(root: Path, quiet: bool) -> int:
    data = load_index(root)
    known = {m["id"]: m for m in data["methods"]}
    blocks, _ = parse_notes(root)
    added, conflicted, updated = 0, 0, 0
    for mid in sorted(blocks):
        entries = blocks[mid]
        if mid not in known:
            entry = _entry_from_blocks(mid, entries)
            data["methods"].append(entry)
            added += 1
            if not quiet:
                print(f"  + {mid} {entry['name']}（首见 {_loc(entry['appearances'][0])}）→ {entry['status']}")
            continue
        cur = known[mid]
        first = sorted(entries, key=lambda e: e["lecture"])[0]
        diffs = []
        for canon in ("trick", "action", "why", "bounds", "order", "pitfall", "hint"):
            new = first["fields"].get(canon, "")
            old = cur.get(canon, "")
            if new and old and _norm(new) != _norm(old):
                diffs.append(CANON_RE_LABEL.get(canon, canon))
        # 新出现的位置（讲/例/时间）补进 appearances
        have = {(a.get("lecture"), a.get("example")) for a in cur.get("appearances", [])}
        for e in entries:
            ev0 = e["evidence"][0] if e["evidence"] else {}
            ex = ev0.get("example", "")
            if (e["lecture"], ex) not in have:
                cur.setdefault("appearances", []).append({
                    "lecture": e["lecture"], "example": ex, "video": ev0.get("video", ""),
                    "time": ev0.get("time", ""), "scene": e["name"]})
                have.add((e["lecture"], ex))
                updated += 1
                if not quiet:
                    print(f"  ~ {mid} 新位置：{_loc(cur['appearances'][-1])}")
        # 证据累计（按 讲+例+时间+标记 去重）
        seen_ev = {(x.get("lecture"), x.get("example"), x.get("time"), x.get("kind"))
                   for x in cur.get("evidence", [])}
        for e in entries:
            for ev in e["evidence"]:
                key = (e["lecture"], ev.get("example", ""), ev.get("time", ""), ev.get("kind", ""))
                if key not in seen_ev:
                    cur.setdefault("evidence", []).append(
                        dict(ev, lecture=ev.get("lecture") or e["lecture"]))
                    seen_ev.add(key)
        if diffs:
            conflicted += 1
            if not quiet:
                print(f"  ! {mid} {cur.get('name', '')}：{', '.join(diffs)} 字段不一致（需裁决）")
    save_index(root, data)
    status = {}
    for m in data["methods"]:
        status[m.get("status", "active")] = status.get(m.get("status", "active"), 0) + 1
    print(f"[ingest] 新增 {added} 条，新位置 {updated} 个，需裁决 {conflicted} 条；"
          f"索引里 active {status.get('active', 0)} / candidate {status.get('candidate', 0)} / "
          f"rejected {status.get('rejected', 0)}")
    return 0


def _norm(s: str) -> str:
    return re.sub(r"[\s`，。、；：,.;:]", "", s or "")


# ------------------------------------------------------------------------ render

def _fmt_entry(m: dict) -> list[str]:
    tags = "".join(f"`[{t}]`" for t in sorted({ev.get("kind") for ev in m.get("evidence", []) if ev.get("kind")}))
    out = [f"### {m['id']} {m.get('name', '（待命名）')}　{tags}".rstrip(), ""]
    first = _loc({"lecture": m.get("first", "")})
    # 首见位置尽量用第一条证据的 讲+例+时间
    evs = m.get("evidence") or []
    if evs:
        ev0 = evs[0]
        first = _loc({"lecture": m.get("first", "") or ev0.get("lecture", ""),
                      "example": ev0.get("example", ""), "video": ev0.get("video", ""),
                      "time": ev0.get("time", "")})
    appear = "、".join(_loc(a) for a in (m.get("appearances") or []) if _loc(a))
    line = f"- **首见**：{first or '—'}"
    if appear:
        line += f"　|　**出现**：{appear}"
    out.append(line)

    is_fw = m.get("kind") == "framework" or str(m.get("id", "")).startswith("F")
    fields = ([("trick", "trick"), ("order", "顺序"), ("pitfall", "最容易卡"), ("hint", "他的提示")]
              if is_fw else
              [("trick", "trick"), ("action", "动作"), ("why", "为什么"), ("bounds", "边界")])
    for key, label in fields:
        value = (m.get(key) or "").strip()
        out.append(f"- **{label}**：{value or '（缺，需补）'}")
    if m.get("notes"):
        out.append(f"- 备注：{m['notes']}")

    ev = m.get("evolution") or []
    if ev:
        out.append("- **演进**：")
        for e in ev:
            out.append(f"  - {_loc(e) or e.get('lecture', '')}：{e.get('change', '')}")
    evi = m.get("evidence") or []
    if evi:
        out.append("- **证据**：")
        for e in evi:
            kind = f"`[{e.get('kind')}]`" if e.get("kind") else ""
            where = _loc(e)
            quote = f"：“{e['quote']}”" if e.get("quote") else ""
            out.append(f"  - {kind} {where}{quote}".rstrip())
    out.append("")
    return out


def render(root: Path) -> int:
    data = load_index(root)
    methods = data.get("methods", [])
    active = sorted([m for m in methods if m.get("status", "active") == "active"],
                    key=lambda m: (0 if str(m.get("id", "")).startswith("M") else 1,
                                   int(ID_RE.match(m["id"]).group(1)) if ID_RE.match(m["id"]) else 999))
    cand = [m for m in methods if m.get("status") == "candidate"]
    rejected = [m for m in methods if m.get("status") == "rejected"]

    lines = ["# 方法汇总", "",
             "> 由 `scripts/index.py --render` 从 `方法索引.json` 渲染，**不要手改**；",
             "> 要改就改 JSON（或按 `prompts/02-方法登记.md` 让 agent 改 JSON），再重新渲染。",
             f"> 更新：{data.get('updated') or '—'}　|　active {len(active)} 条、"
             f"候选 {len(cand)} 条、已否决 {len(rejected)} 条", ""]
    if not methods:
        lines.append("（还没有登记任何方法）")
    if active:
        lines += ["## 索引表", "",
                  "| 编号 | 方法 | trick（一眼识别） | 首见（讲·例·时间） | 证据 |", "|---|---|---|---|---|"]
        for m in active:
            tag = "原话" if any(e.get("kind") == "原话" for e in m.get("evidence", [])) else "补充"
            trick = (m.get("trick") or "").replace("|", "\\|")[:70]
            ev0 = (m.get("evidence") or [{}])[0]
            first_loc = _loc({"lecture": m.get("first", "") or ev0.get("lecture", ""),
                              "example": ev0.get("example", ""), "video": ev0.get("video", ""),
                              "time": ev0.get("time", "")})
            lines.append(f"| {m['id']} | {m.get('name', '')} | {trick} | {first_loc or '—'} | `[{tag}]` |")
        lines.append("")
        for m in active:
            lines += _fmt_entry(m)
    if cand:
        lines += ["## 候选区（证据不足或未裁决，别当结论用）", ""]
        for m in cand:
            lines.append(f"- **{m['id']} {m.get('name', '')}**（{m.get('first', '')}）"
                         f"：{(m.get('trick') or m.get('action') or '')[:80]}")
        lines.append("")
    if rejected:
        lines += ["## 已否决（留档，避免反复讨论）", ""]
        for m in rejected:
            lines.append(f"- **{m['id']} {m.get('name', '')}**：{m.get('notes', '')}")
        lines.append("")
    (root / "方法汇总.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[render] {root / '方法汇总.md'}　active {len(active)} / candidate {len(cand)} / rejected {len(rejected)}")
    return 0


# ------------------------------------------------------------------------- check

def check(root: Path, strict: bool) -> int:
    data = load_index(root)
    methods = data.get("methods", [])
    lectures = lecture_files(root)
    blocks, _ = parse_notes(root)
    errors, warns = [], []

    seen = set()
    for m in methods:
        mid = m.get("id", "")
        if not ID_RE.match(mid):
            errors.append(f"编号不规范：{mid!r}（应为 M01/F01…）")
        if mid in seen:
            errors.append(f"重号：{mid}")
        seen.add(mid)
        if not (m.get("name") or "").strip():
            warns.append(f"{mid} 没有名字")
        is_fw = m.get("kind") == "framework" or str(mid).startswith("F")
        req = ("trick", "order") if is_fw else ("trick", "action")
        opt = ("pitfall", "hint") if is_fw else ("why", "bounds")
        label = {"trick": "trick", "order": "顺序", "action": "动作",
                 "pitfall": "最容易卡", "hint": "他的提示", "why": "为什么", "bounds": "边界"}
        for f in req:
            if not (m.get(f) or "").strip():
                errors.append(f"{mid} 缺「{label[f]}」")
        for f in opt:
            if not (m.get(f) or "").strip():
                warns.append(f"{mid} 缺「{label[f]}」")
        if m.get("first") and lectures and m["first"] not in lectures:
            errors.append(f"{mid} 的 first={m['first']} 没有对应的讲次文件")
        for a in m.get("appearances", []):
            if a.get("lecture") and lectures and a["lecture"] not in lectures:
                errors.append(f"{mid} 的 appearances 指向不存在的讲次 {a['lecture']}")
            if not a.get("example"):
                warns.append(f"{mid} 的一个出现位置没写例题号（{_loc(a) or '?'}）")
            if not a.get("time"):
                warns.append(f"{mid} 的一个出现位置没写时间（{_loc(a) or '?'}）")
        if not m.get("evidence"):
            warns.append(f"{mid} 没有证据行（[原话]/[补充] + 位置）")
        for e in m.get("evidence", []):
            if not e.get("time"):
                warns.append(f"{mid} 有一条证据没有时间戳")
            if e.get("lecture") and lectures and e["lecture"] not in lectures:
                errors.append(f"{mid} 的证据指向不存在的讲次 {e['lecture']}")

    for mid in blocks:
        if mid not in seen:
            errors.append(f"笔记里出现了 {mid}，但索引里没登记（先跑 --ingest）")
        for e in blocks[mid]:
            if not e.get("evidence"):
                warns.append(f"{mid} 在 {e['lecture']} 的条目没有证据行")
    for mid in seen:
        if blocks and mid not in blocks:
            errors.append(f"索引里的 {mid} 在任何讲次笔记里都找不到（悬空）")

    print(f"[check] 方法 {len(methods)} 条，讲次 {len(lectures)} 个，笔记里出现 {len(blocks)} 个编号")
    for e in errors:
        print(f"  [error] {e}")
    for w in warns:
        print(f"  [warn] {w}")
    if not errors and not warns:
        print("  ✓ 索引自洽")
    if errors or (strict and warns):
        print(f"[check] 未通过：{len(errors)} 错 / {len(warns)} 警")
        return 1
    print(f"[check] 通过（{len(warns)} 条警告）")
    return 0


def main() -> int:
    if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default="课程")
    ap.add_argument("--ingest", action="store_true", help="收新条目进 JSON（有证据→active，否则 candidate）")
    ap.add_argument("--render", action="store_true", help="JSON -> 方法汇总.md")
    ap.add_argument("--check", action="store_true", help="校验索引")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--strict", action="store_true", help="警告也算失败")
    args = ap.parse_args()

    root = Path(args.root)
    if not root.is_dir():
        raise SystemExit(f"[error] 根目录不存在：{root}")
    if not (args.ingest or args.render or args.check):
        ap.error("至少给一个动作：--ingest / --render / --check")
    rc = 0
    if args.ingest:
        rc |= ingest(root, args.quiet)
    if args.render:
        rc |= render(root)
    if args.check:
        rc |= check(root, args.strict)
    return rc


if __name__ == "__main__":
    sys.exit(main())
