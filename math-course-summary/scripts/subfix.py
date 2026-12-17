#!/usr/bin/env python3
"""Deterministic term fix for ASR output: apply a {错法: 正确写法} table.

ASR 的错误在中文数学课里几乎全是**同音替换**（洛必达→罗必达、准线→准县、
判别式→判必式），所以可以用一张表机械修正。这一步是**内部步骤**，不是交付物。

    python subfix.py 纠错表.json transcripts/ --dry-run     # 只看命中
    python subfix.py 纠错表.json transcripts/               # 真改
    python subfix.py 纠错表.json transcripts/ --only md --min-len 3

纠错表格式（JSON 对象）：
    {"罗必达": "洛必达", "准县": "准线", "_备注": "下划线开头的是注释，不参与替换"}
    {"正则表达式": {"replace": "替换成", "regex": true}}
"""
import argparse
import json
import re
import sys
from pathlib import Path

CJK = re.compile(r"[\u4e00-\u9fff]")


def load_table(path: Path, min_len: int) -> list[tuple[str, str]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise SystemExit(f"[error] {path} 必须是 JSON 对象：{{错法: 正确写法}}")
    rules: list[tuple[str, str]] = []
    for key, value in raw.items():
        if key.startswith("_"):
            continue
        if isinstance(value, dict):
            if not value.get("regex"):
                raise SystemExit(f"[error] 对象格式只允许配 \"regex\": true（{key!r}）")
            rules.append((key, str(value.get("replace", ""))))
            continue
        if not isinstance(value, str):
            raise SystemExit(f"[error] {key!r} 的值必须是字符串")
        # 中文单字替换必然误伤（"线"→"县"会把"直线"变成"直县"）
        if len(key) < min_len and CJK.search(key):
            print(f"[warn] 跳过 {key!r}：中文键短于 {min_len} 字", file=sys.stderr)
            continue
        rules.append((re.escape(key), value))
    return rules


def main() -> int:
    if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("table", help="纠错表 JSON")
    ap.add_argument("inputs", nargs="+", help="要修的文件或目录")
    ap.add_argument("--only", choices=["md", "txt", "all"], default="all")
    ap.add_argument("--min-len", type=int, default=2)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--loud", type=int, default=200, help="单条命中超过这个数就告警")
    args = ap.parse_args()

    rules = load_table(Path(args.table), args.min_len)
    if not rules:
        print("[info] 表里没有可用的规则")
        return 0

    exts = {"md": {".md"}, "txt": {".txt"}, "all": {".md", ".txt"}}[args.only]
    files: list[Path] = []
    for raw in args.inputs:
        p = Path(raw)
        if p.is_dir():
            files += sorted(f for f in p.iterdir() if f.suffix.lower() in exts)
        elif p.is_file():
            files.append(p)
        else:
            print(f"[warn] 不存在：{raw}", file=sys.stderr)
    if not files:
        raise SystemExit("[error] 没有可处理的 .md/.txt")

    total = 0
    changed = 0
    for f in files:
        original = f.read_text(encoding="utf-8")
        text = original
        hits = []
        for pattern, repl in rules:
            text, n = re.subn(pattern, repl, text)
            if n:
                hits.append((pattern, n))
        if not hits:
            continue
        n_all = sum(n for _, n in hits)
        total += n_all
        detail = "，".join(f"{p}×{n}" for p, n in sorted(hits, key=lambda x: -x[1]))
        print(f"{f.name}: {n_all} 处　{detail}")
        loud = [p for p, n in hits if n > args.loud]
        if loud:
            print(f"  [warn] 命中过多，可能误伤，先核对这些：{', '.join(loud)}", file=sys.stderr)
        if not args.dry_run and text != original:
            f.write_text(text, encoding="utf-8")
            changed += 1
    if args.dry_run:
        print(f"[dry-run] 共 {total} 处，{len(files)} 个文件里命中；什么都没写")
    else:
        print(f"[done] 共 {total} 处，改了 {changed} 个文件")
    return 0


if __name__ == "__main__":
    sys.exit(main())
