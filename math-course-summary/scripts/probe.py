#!/usr/bin/env python3
"""Inventory the course material: videos, photo PDFs, images.

Standard library only -- no installs. Reads mp4/mov/m4v box structure for duration,
resolution and which track kinds exist (so you know up front whether you need ASR at
all), and counts pages / embedded JPEGs inside a PDF (so you know whether it is a
photo PDF or a text PDF).

    python probe.py <素材目录或文件...> --root 课程
"""
import argparse
import json
import re
import struct
import sys
from pathlib import Path

VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".m4v", ".avi", ".flv", ".webm", ".ts", ".wmv"}
PDF_EXTS = {".pdf"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
SKIP_DIRS = {"transcripts", "images", "识图", "node_modules", ".git", "__pycache__"}


# --------------------------------------------------------------------------- video

def _mvhd_duration(blob: bytes) -> float | None:
    i = blob.find(b"mvhd")
    if i <= 0 or len(blob) < i + 40:
        return None
    version = blob[i + 4]
    try:
        if version == 0:
            timescale, duration = struct.unpack(">II", blob[i + 16:i + 24])
        else:
            timescale = struct.unpack(">I", blob[i + 24:i + 28])[0]
            duration = struct.unpack(">Q", blob[i + 28:i + 36])[0]
    except struct.error:
        return None
    return duration / timescale if timescale else None


def _tkhd_size(blob: bytes) -> tuple[int, int] | None:
    j = blob.find(b"tkhd")
    if j <= 4:
        return None
    try:
        box_len = struct.unpack(">I", blob[j - 4:j])[0]
        end = j - 4 + box_len
        w, h = struct.unpack(">II", blob[end - 8:end])
    except struct.error:
        return None
    if not (0 < w < 1e6 and 0 < h < 1e6):
        return None
    return round(w / 65536), round(h / 65536)


def probe_video(path: Path) -> dict:
    size = path.stat().st_size
    window = 8 * 1024 * 1024
    with path.open("rb") as f:
        head = f.read(window)
        tail = b""
        if size > window:
            f.seek(max(0, size - window))
            tail = f.read()
    blob = head + tail
    handlers = set(re.findall(rb"(vide|soun|subt|sbtl|text|hint)\x00", blob))
    return {
        "file": path.name,
        "path": str(path),
        "size_mb": round(size / 1e6, 1),
        "duration": _mvhd_duration(blob),
        "resolution": _tkhd_size(blob),
        "has_audio": b"soun" in handlers,
        "has_subs": bool(handlers & {b"subt", b"sbtl", b"text"}),
    }


# ----------------------------------------------------------------------------- pdf

def probe_pdf(path: Path) -> dict:
    data = path.read_bytes()
    pages = len(re.findall(rb"/Type\s*/Page[^s]", data))
    count = re.search(rb"/Count\s+(\d+)", data)
    jpeg = len(re.findall(rb"/DCTDecode", data))
    jpx = len(re.findall(rb"/JPXDecode", data))
    fonts = len(re.findall(rb"/Font", data))
    dims = re.search(rb"/Width\s+(\d+)\s*/Height\s+(\d+)", data)
    return {
        "file": path.name,
        "path": str(path),
        "size_mb": round(len(data) / 1e6, 1),
        "pages": int(count.group(1)) if count else pages,
        "page_objects": pages,
        "jpeg_images": jpeg,
        "jpx_images": jpx,
        "font_objects": fonts,
        "first_image_size": [int(dims.group(1)), int(dims.group(2))] if dims else None,
        "kind": "photo" if (jpeg or jpx) and not fonts else ("photo+text" if jpeg or jpx else "text"),
    }


# ----------------------------------------------------------------------------- main

def hms(seconds: float | None) -> str:
    if not seconds:
        return "?"
    s = int(seconds)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def collect(inputs: list[str]) -> tuple[list[Path], list[Path], list[Path]]:
    vids, pdfs, imgs = [], [], []
    for raw in inputs:
        p = Path(raw)
        if p.is_dir():
            for f in sorted(p.rglob("*")):
                if not f.is_file():
                    continue
                if any(part in SKIP_DIRS for part in f.parts):
                    continue
                ext = f.suffix.lower()
                if ext in VIDEO_EXTS:
                    vids.append(f)
                elif ext in PDF_EXTS:
                    pdfs.append(f)
                elif ext in IMAGE_EXTS:
                    imgs.append(f)
        elif p.is_file():
            ext = p.suffix.lower()
            (vids if ext in VIDEO_EXTS else pdfs if ext in PDF_EXTS else imgs).append(p)
        else:
            print(f"[warn] 路径不存在，跳过：{raw}", file=sys.stderr)
    return vids, pdfs, imgs


def render_md(videos: list[dict], pdfs: list[dict], images: list[Path], root: Path) -> str:
    total = sum(v["duration"] or 0 for v in videos)
    out = ["# 素材清单", ""]
    out.append(f"扫描时间：{__import__('datetime').datetime.now():%Y-%m-%d %H:%M}　"
               f"根目录：`{root}`")
    out.append("")
    out.append(f"## 视频（{len(videos)} 个，合计 {hms(total)}）")
    out.append("")
    if videos:
        out.append("| # | 文件 | 时长 | 分辨率 | 大小 | 音轨 | 字幕轨 |")
        out.append("|---|---|---|---|---|---|---|")
        for i, v in enumerate(videos, 1):
            res = f"{v['resolution'][0]}x{v['resolution'][1]}" if v["resolution"] else "?"
            out.append(f"| {i:02d} | {v['file']} | {hms(v['duration'])} | {res} | "
                       f"{v['size_mb']}MB | {'有' if v['has_audio'] else '**无**'} | "
                       f"{'**有**' if v['has_subs'] else '无'} |")
    else:
        out.append("（没有找到视频）")
    out.append("")
    out.append(f"## PDF（{len(pdfs)} 个）")
    out.append("")
    if pdfs:
        out.append("| 文件 | 页数 | 页内图片 | 字体对象 | 判定 |")
        out.append("|---|---|---|---|---|")
        for p in pdfs:
            kind = {"photo": "**照片型**（要识图）", "photo+text": "照片+文字（先试抽图）",
                    "text": "文字型（直接抽文字更准）"}[p["kind"]]
            out.append(f"| {p['file']} | {p['pages']} | {p['jpeg_images'] + p['jpx_images']} | "
                       f"{p['font_objects']} | {kind} |")
    else:
        out.append("（没有找到 PDF）")
    out.append("")
    if images:
        out.append(f"## 散图（{len(images)} 个）")
        out.append("")
        for p in images[:20]:
            out.append(f"- {p.name}")
        if len(images) > 20:
            out.append(f"- …另有 {len(images) - 20} 个")
        out.append("")
    out.append("## 下一步（按这张表决定）")
    out.append("")
    if any(not v["has_audio"] for v in videos):
        out.append("- 有视频**没有音轨**：那一段只能靠照片补，别浪费时间跑 ASR。")
    if any(v["has_subs"] for v in videos):
        out.append("- 有视频带**字幕轨**：优先抽字幕轨，比 ASR 准且快（见 SKILL.md 阶段 2a）。")
    else:
        out.append("- 所有视频都**没有字幕轨**：走本地 ASR（阶段 2b）。")
    if any(p["kind"] != "text" for p in pdfs):
        out.append("- 照片型 PDF：走 `scripts/pdf_pages.py` 抽页再识图（阶段 3）。")
    return "\n".join(out) + "\n"


def main() -> int:
    if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="+", help="素材目录或文件")
    ap.add_argument("--root", default="课程", help="课程根目录，清单写到这里（默认 ./课程）")
    ap.add_argument("--json", action="store_true", help="同时写 素材清单.json（check.py 要用）")
    args = ap.parse_args()

    vids, pdfs, imgs = collect(args.inputs)
    videos = [probe_video(v) for v in vids]
    pdfs_info = [probe_pdf(p) for p in pdfs]
    root = Path(args.root)
    root.mkdir(parents=True, exist_ok=True)

    md = render_md(videos, pdfs_info, imgs, root)
    (root / "素材清单.md").write_text(md, encoding="utf-8")
    total = sum(v["duration"] or 0 for v in videos)
    print(md)
    print(f"[done] {root / '素材清单.md'}　视频 {len(videos)} 个 / {hms(total)}　"
          f"PDF {len(pdfs_info)} 个 / {sum(p['pages'] for p in pdfs_info)} 页")

    if args.json:
        payload = {"root": str(root.resolve()), "videos": videos, "pdfs": pdfs_info,
                   "images": [str(p) for p in imgs]}
        (root / "素材清单.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"[done] {root / '素材清单.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
