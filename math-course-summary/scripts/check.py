#!/usr/bin/env python3
"""Mechanical checks on the finished notes -- the part that should not rely on trust.

六类检查：
  1. LaTeX：$ 配对、\\left/\\right 配对、\\begin/\\end 配对、公式里的中文与全角标点
  2. 时间戳：`[原话]`/`[补充]` 的时间必须是字幕里真实存在的整秒，且必须三段式
  3. 证据分布：`[原话]`/`[补充]`/`[外推]` 计数；`[外推]` 只允许出现在"外推"小节
  4. 编号闭环：笔记里的 M 编号必须在 方法索引.json 里；反过来不许悬空
  5. 覆盖度：视频有转录吗？转录覆盖到片尾了吗？照片页都识过图了吗？
  6. 占位符：`⟦?⟧` 有几处、在哪 —— 这些是"看不懂就承认"的地方，交付时要一起报

    python check.py --root 课程
    python check.py --root 课程 --strict     # 警告也算失败
"""
import argparse
import json
import re
import sys
from pathlib import Path

EXCLUDE = {"方法汇总.md", "总览.md", "交付报告.md", "校验报告.md", "素材清单.md", "待确认.md"}
MATH_RE = re.compile(r"\$\$(.+?)\$\$|\$(.+?)\$", re.S)
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
FULLWIDTH_RE = re.compile(r"[，。；：？！（）【】、“”]")
TIME_FULL_RE = re.compile(r"\b(\d{1,3}):(\d{2}):(\d{2})\b")
TIME_SHORT_RE = re.compile(r"(?<![\d:])\b(\d{1,2}):(\d{2})\b(?![\d:])")
MID_RE = re.compile(r"^###\s+(M\d{2,3})\b", re.M)
TAG_RE = re.compile(r"\[(原话|补充|外推)\]")
PLACEHOLDER = "⟦?⟧"


def lecture_files(root: Path) -> list[Path]:
    return [p for p in sorted(root.glob("*.md")) if p.name not in EXCLUDE and re.search(r"第\d+讲", p.name)]


def parse_front(text: str) -> dict:
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end < 0:
        return {}
    out = {}
    for line in text[3:end].splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def transcript_times(root: Path) -> dict[str, set[int]]:
    """{转录文件名stem: {秒集合}}"""
    out: dict[str, set[int]] = {}
    tdir = root / "transcripts"
    if not tdir.is_dir():
        return out
    for f in tdir.glob("*.md"):
        secs = set()
        for line in f.read_text(encoding="utf-8").splitlines():
            m = re.match(r"\[(\d{2,3}):(\d{2}):(\d{2})\]", line)
            if m:
                h, mi, s = (int(x) for x in m.groups())
                secs.add(h * 3600 + mi * 60 + s)
        out[f.stem] = secs
    return out


def check_latex(text: str, name: str) -> tuple[list[str], list[str]]:
    errs, warns = [], []
    stripped = text.replace("$$", "\x00")
    if stripped.count("$") % 2:
        errs.append(f"{name}: `$` 数量是奇数（行内公式没配平）")
    if text.count("\\left") != text.count("\\right"):
        errs.append(f"{name}: \\left {text.count('\\left')} 个 / \\right {text.count('\\right')} 个，不配对")

    stack = []
    for m in re.finditer(r"\\(begin|end)\{([a-zA-Z*]+)\}", text):
        kind, env = m.group(1), m.group(2)
        if kind == "begin":
            stack.append(env)
        elif not stack or stack[-1] != env:
            errs.append(f"{name}: \\end{{{env}}} 与栈顶 {stack[-1] if stack else '空'} 不匹配")
            break
        else:
            stack.pop()
    if stack:
        errs.append(f"{name}: 有未闭合的环境 {stack}")

    cjk, fw = 0, 0
    for m in MATH_RE.finditer(text):
        body = m.group(1) or m.group(2) or ""
        if CJK_RE.search(body):
            cjk += 1
        if FULLWIDTH_RE.search(body):
            fw += 1
    if cjk:
        errs.append(f"{name}: {cjk} 处公式里混了中文（用 \\text{{}}）")
    if fw:
        errs.append(f"{name}: {fw} 处公式里用了全角标点")

    outside = MATH_RE.sub("", text)
    bare = len(re.findall(r"(?<![\\$])[_^](?![{])", outside))
    if bare:
        warns.append(f"{name}: 公式外有 {bare} 个裸 _ 或 ^（可能是没加 $）")
    return errs, warns


def check_times(text: str, name: str, all_times: dict[str, set[int]],
                stems: list[str]) -> tuple[list[str], list[str]]:
    errs, warns = [], []
    union: set[int] = set().union(*all_times.values()) if all_times else set()
    pools = {"" : union}
    for idx, stem in enumerate(stems, 1):
        if stem in all_times:
            pools[f"v{idx}"] = all_times[stem]
    lines = text.splitlines()
    for i, line in enumerate(lines, 1):
        if not TAG_RE.search(line):
            continue
        for m in TIME_SHORT_RE.finditer(line):
            if TIME_FULL_RE.search(line):
                continue
            errs.append(f"{name}:{i} 两段式时间 `{m.group(0)}`，必须写成 HH:MM:SS")
        prefixed = re.search(r"\bv(\d+)\b", line)
        pool = pools.get(f"v{prefixed.group(1)}", union) if prefixed else union
        if not pool:
            continue
        for m in TIME_FULL_RE.finditer(line):
            h, mi, s = (int(x) for x in m.groups())
            total = h * 3600 + mi * 60 + s
            if total in pool:
                continue
            if any(abs(total - t) <= 2 for t in pool):
                warns.append(f"{name}:{i} `{m.group(0)}` 与字幕差 ≤2 秒（取整误差？）")
                continue
            errs.append(f"{name}:{i} `{m.group(0)}` 在字幕里不存在（时间戳是编的）")
    return errs, warns


def check_tags(text: str, name: str) -> tuple[list[str], list[str], dict]:
    errs, warns = [], []
    counts = {k: len(re.findall(rf"\[{k}\]", text)) for k in ("原话", "补充", "外推")}
    if counts["原话"] + counts["补充"] == 0:
        warns.append(f"{name}: 一条 `[原话]`/`[补充]` 都没有（总结是不是没挂证据？）")
    # [外推] 只允许出现在标题含"外推"的小节里
    section = ""
    for i, line in enumerate(text.splitlines(), 1):
        if line.startswith("#"):
            section = line
        elif "[外推]" in line and "外推" not in section:
            errs.append(f"{name}:{i} `[外推]` 出现在「{section.strip('# ')}」小节，只允许放在『外推』小节")
    return errs, warns, counts


def check_coverage(root: Path) -> tuple[list[str], list[str]]:
    errs, warns = [], []
    manifest = root / "素材清单.json"
    if not manifest.exists():
        warns.append("没有 素材清单.json（先跑 scripts/probe.py --json 才有覆盖度检查）")
        return errs, warns
    data = json.loads(manifest.read_text(encoding="utf-8"))
    tdir = root / "transcripts"
    for v in data.get("videos", []):
        stem = Path(v["file"]).stem
        f = tdir / f"{stem}.md"
        if not f.exists():
            if v.get("has_audio", True):
                warns.append(f"视频没有转录：{v['file']}")
            continue
        last = 0
        for line in f.read_text(encoding="utf-8").splitlines():
            m = re.match(r"\[(\d+):(\d{2}):(\d{2})\]", line)
            if m:
                last = max(last, int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)))
        dur = v.get("duration") or 0
        if dur and last and last / dur < 0.8:
            warns.append(f"{stem} 只覆盖到 {last // 60}分 / 全长 {int(dur) // 60}分（{last / dur:.0%}），"
                         f"可能中途断了")
    idir = root / "识图"
    if idir.is_dir():
        pdfs = data.get("pdfs", [])
        for p in pdfs:
            pages = p.get("pages", 0)
            stem = Path(p["file"]).stem
            if not pages:
                continue
            got = len(list(idir.glob(f"{stem}*.md")))
            if got < pages:
                warns.append(f"照片 PDF《{p['file']}》：{pages} 页，识图产出 {got} 页")
    return errs, warns


def main() -> int:
    if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default="课程")
    ap.add_argument("--strict", action="store_true")
    args = ap.parse_args()

    root = Path(args.root)
    if not root.is_dir():
        raise SystemExit(f"[error] 根目录不存在：{root}")
    lectures = lecture_files(root)
    if not lectures:
        raise SystemExit(f"[error] {root} 下没有 `第NN讲*.md` 形式的讲次笔记")

    all_times = transcript_times(root)
    errs: list[str] = []
    warns: list[str] = []
    tag_stats: dict[str, dict] = {}
    placeholders: list[tuple[str, int]] = []

    index_ids: set[str] = set()
    idx = root / "方法索引.json"
    if idx.exists():
        for m in json.loads(idx.read_text(encoding="utf-8")).get("methods", []):
            index_ids.add(m.get("id", ""))

    for f in lectures:
        text = f.read_text(encoding="utf-8")
        fm = parse_front(text)
        stems = [Path(s.strip()).stem for s in re.split(r"[+＋、,，]", fm.get("视频", "")) if s.strip()]
        e1, w1 = check_latex(text, f.name)
        e2, w2 = check_times(text, f.name, all_times, stems)
        e3, w3, counts = check_tags(text, f.name)
        errs += e1 + e2 + e3
        warns += w1 + w2 + w3
        tag_stats[f.name] = counts
        n_ph = text.count(PLACEHOLDER)
        if n_ph:
            placeholders.append((f.name, n_ph))
        for mid in re.findall(r"\bM\d{2,3}\b", text):
            if index_ids and mid not in index_ids:
                errs.append(f"{f.name}: 方法 {mid} 没在 方法索引.json 里（先 --ingest）")
        if "## 待确认" in text and not re.search(r"## 待确认\s*\n\s*-\s*\S", text):
            warns.append(f"{f.name}: 有『待确认』小节但是空的（没有就整节删掉）")

    e4, w4 = check_coverage(root)
    errs += e4
    warns += w4

    # 输出报告
    lines = ["# 校验报告", "", f"根目录：`{root.resolve()}`　讲次 {len(lectures)} 个，"
                               f"转录 {len(all_times)} 份", ""]
    lines += ["## 证据分布（每条讲次里各类标注的数量）", "",
              "| 讲次 | [原话] | [补充] | [外推] |", "|---|---|---|---|"]
    for name, c in tag_stats.items():
        lines.append(f"| {name} | {c['原话']} | {c['补充']} | {c['外推']} |")
    lines.append("")
    lines += ["## 未解决占位符（⟦?⟧）", ""]
    if placeholders:
        for name, n in placeholders:
            lines.append(f"- {name}：{n} 处")
    else:
        lines.append("- 无")
    lines.append("")
    lines += ["## 错误", ""] + ([f"- {e}" for e in errs] or ["- 无"])
    lines += ["", "## 警告", ""] + ([f"- {w}" for w in warns] or ["- 无"])
    (root / "校验报告.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"[check] {len(lectures)} 讲 / {len(all_times)} 份转录 → {root / '校验报告.md'}")
    for e in errs:
        print(f"  [error] {e}")
    for w in warns:
        print(f"  [warn] {w}")
    if not errs:
        print(f"[check] 通过（{len(warns)} 条警告）")
    else:
        print(f"[check] 未通过：{len(errs)} 个错误")
    if errs or (args.strict and warns):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
