#!/usr/bin/env python3
"""Turn a photo-style PDF into per-page images, so a vision model can read them.

Photo PDFs store each page as one /DCTDecode (JPEG) image, so the bytes are already
in the file -- this pulls them out with the standard library, no PDF library needed.
Text PDFs have no page images; this tells you so instead of producing nothing.

    python pdf_pages.py 讲义.pdf -o images/讲义
    python pdf_pages.py 讲义.pdf -o images/讲义 --tile 2x2      # 4 quadrants per page
    python pdf_pages.py 讲义.pdf -o images/讲义 --max-width 1800

--tile / --max-width need Pillow (optional). Everything else is stdlib.
"""
import argparse
import json
import re
import sys
from pathlib import Path

try:
    from PIL import Image
    HAVE_PIL = True
except Exception:
    HAVE_PIL = False


def extract_jpegs(pdf: Path, outdir: Path) -> list[dict]:
    data = pdf.read_bytes()
    pages = []
    seen = set()
    for m in re.finditer(rb"(\d+)\s+0\s+obj(.{0,3000}?)stream\r?\n", data, re.S):
        header = m.group(2)
        if b"/Image" not in header:
            continue
        if b"/DCTDecode" not in header:
            if b"/JPXDecode" in header:
                print(f"[warn] 对象 {m.group(1).decode()} 是 JPEG2000，跳过（少见）", file=sys.stderr)
            continue
        start = m.end()
        end = data.find(b"endstream", start)
        if end < 0:
            continue
        blob = data[start:end].rstrip(b"\r\n")
        if not blob.startswith(b"\xff\xd8"):
            continue
        w = re.search(rb"/Width\s+(\d+)", header)
        h = re.search(rb"/Height\s+(\d+)", header)
        width = int(w.group(1)) if w else 0
        height = int(h.group(1)) if h else 0
        key = (width, height, len(blob))
        if key in seen:          # 同一张图被多页复用，别重复写
            continue
        seen.add(key)
        pages.append({"obj": int(m.group(1)), "bytes": blob, "width": width, "height": height})
    # 页序：对象号通常随页序递增；同一页的更小插图会排在后面，按面积过滤掉
    pages.sort(key=lambda p: p["obj"])
    if pages:
        big = max(p["width"] * p["height"] for p in pages)
        pages = [p for p in pages if p["width"] * p["height"] >= big * 0.25]
    outdir.mkdir(parents=True, exist_ok=True)
    written = []
    for i, p in enumerate(pages, 1):
        name = f"p{i:02d}.jpg"
        (outdir / name).write_bytes(p["bytes"])
        written.append({"page": i, "file": name, "width": p["width"], "height": p["height"],
                        "bytes": len(p["bytes"])})
    return written


def tile_page(path: Path, rows: int, cols: int, overlap: float) -> list[dict]:
    img = Image.open(path)
    W, H = img.size
    tw, th = W // cols, H // rows
    ox, oy = int(tw * overlap), int(th * overlap)
    out = []
    for r in range(rows):
        for c in range(cols):
            left = max(0, c * tw - ox)
            top = max(0, r * th - oy)
            right = min(W, (c + 1) * tw + ox)
            bottom = min(H, (r + 1) * th + oy)
            piece = img.crop((left, top, right, bottom))
            name = f"{path.stem}-r{r + 1}c{c + 1}.jpg"
            piece.save(path.parent / name, quality=92)
            out.append({"file": name, "box": [left, top, right, bottom]})
    return out


def main() -> int:
    if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdf")
    ap.add_argument("-o", "--outdir", required=True)
    ap.add_argument("--max-width", type=int, default=0, help="超过就等比缩到这个宽度（需 Pillow）")
    ap.add_argument("--tile", default="", help="切块，如 2x2 = 2 行 2 列（需 Pillow）")
    ap.add_argument("--overlap", type=float, default=0.06, help="切块重叠比例（默认 0.06）")
    args = ap.parse_args()

    pdf = Path(args.pdf)
    if not pdf.is_file():
        print(f"[error] 找不到 {pdf}", file=sys.stderr)
        return 1
    outdir = Path(args.outdir)
    written = extract_jpegs(pdf, outdir)
    if not written:
        print("[error] 这个 PDF 里没有整页 JPEG —— 它多半是**文字型 PDF**。\n"
              "        文字型别识图，直接抄文字更准：先用任何 PDF 阅读器导出文本，\n"
              "        或 pip install pypdf 后 `python -c \"import pypdf;...\"` 抽文字。", file=sys.stderr)
        return 2

    do_tile = bool(args.tile)
    do_resize = args.max_width > 0
    if (do_tile or do_resize) and not HAVE_PIL:
        print("[warn] 没装 Pillow，--tile/--max-width 跳过（pip install pillow）", file=sys.stderr)
        do_tile = do_resize = False

    manifest = {"pdf": str(pdf), "outdir": str(outdir), "pages": []}
    for p in written:
        path = outdir / p["file"]
        entry = dict(p)
        if do_resize:
            img = Image.open(path)
            if img.width > args.max_width:
                ratio = args.max_width / img.width
                img = img.resize((args.max_width, int(img.height * ratio)), Image.LANCZOS)
                img.save(path, quality=92)
                entry["resized_to"] = [img.width, img.height]
        if do_tile:
            rows, cols = (int(x) for x in args.tile.lower().split("x"))
            entry["tiles"] = tile_page(path, rows, cols, args.overlap)
        manifest["pages"].append(entry)
        note = f"{entry['width']}x{entry['height']}"
        if do_tile:
            note += f" → {len(entry['tiles'])} 块"
        print(f"  p{entry['page']:02d}  {note}  {entry['bytes'] / 1e6:.2f} MB")

    (outdir / "_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\n[done] {len(written)} 页 -> {outdir}　清单 {outdir / '_manifest.json'}")
    if do_tile:
        print("[hint] 识图时优先看切块（r1c1 这种），整页只用来确认版式")
    return 0


if __name__ == "__main__":
    sys.exit(main())
