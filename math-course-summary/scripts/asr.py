#!/usr/bin/env python3
"""Local video/audio -> timestamped transcript (faster-whisper, GPU first).

Writes `<stem>.md` (每行前置 [HH:MM:SS]，供总结时引用) and `<stem>.txt` (纯文本).
视频直接丢进来即可：faster-whisper 用 PyAV 解码，不需要另外装 ffmpeg。

    python asr.py --check                                  # 先自检能不能跑
    python asr.py 素材/ -o transcripts                      # 批量
    python asr.py 第01讲.mp4 -o transcripts --initial-prompt "洛必达 柯西 判别式"
    python asr.py 素材/ -o transcripts --force              # 重做已有

首次会下模型权重（GPU 1.6G）。国内连不上 HuggingFace 见下方 HF 提示。
"""
import argparse
import sys
import time
from pathlib import Path

MEDIA_EXTS = {".mp4", ".mkv", ".mov", ".m4v", ".avi", ".flv", ".webm", ".ts", ".wmv",
              ".m4a", ".mp3", ".wav", ".flac", ".aac", ".opus", ".ogg"}
MODEL_GPU, MODEL_CPU = "large-v3-turbo", "small"

DOWNLOAD_HINT = """[hint] 模型下载失败。如果你在国内：
       PowerShell:  $env:HF_ENDPOINT='https://hf-mirror.com'; $env:HF_HUB_DISABLE_XET='1'
       bash:        export HF_ENDPOINT=https://hf-mirror.com HF_HUB_DISABLE_XET=1
       两件事都要做（镜像 + 关 Xet）。或换小模型：--model small --device cpu
       建议把 HF_HOME 指到大盘：$env:HF_HOME='D:\\hf'"""


def hms(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def pick_device(requested: str) -> tuple[str, str]:
    """8G 显存够 int8_float16；CPU 用 int8。"""
    import ctranslate2
    if requested == "cpu":
        return "cpu", "int8"
    try:
        if ctranslate2.get_cuda_device_count() < 1:
            raise RuntimeError("CTranslate2 看不到 CUDA 设备")
        return "cuda", "int8_float16"
    except Exception as e:
        if requested == "cuda":
            raise
        print(f"[warn] CUDA 不可用（{e}），退回 CPU（会慢一个数量级）", file=sys.stderr)
        return "cpu", "int8"


def load_model(name: str | None, device: str, compute_type: str, threads: int | None):
    from faster_whisper import WhisperModel
    model_name = name or (MODEL_GPU if device == "cuda" else MODEL_CPU)
    print(f"[info] 加载 {model_name} on {device}/{compute_type}", flush=True)
    t0 = time.time()
    try:
        model = WhisperModel(model_name, device=device, compute_type=compute_type,
                             cpu_threads=threads or 0)
    except Exception as e:
        msg = str(e).lower()
        if "connect" in msg or "snapshot" in msg or "download" in msg or "resolve" in msg:
            print(DOWNLOAD_HINT, file=sys.stderr)
            raise
        if device != "cuda":
            raise
        print(f"[warn] CUDA 加载失败（{e}），退回 CPU small", file=sys.stderr)
        return load_model(MODEL_CPU, "cpu", "int8", threads), MODEL_CPU, "cpu"
    print(f"[info] 模型就绪，用时 {time.time() - t0:.1f}s", flush=True)
    return model, model_name, device


def transcribe_one(model, media: Path, outdir: Path, language: str | None,
                   beam: int, initial_prompt: str | None) -> int:
    stem = media.stem
    segments, info = model.transcribe(
        str(media),
        language=language,
        vad_filter=True,                    # 跳过静音，长课更快
        condition_on_previous_text=False,   # 断开 Whisper 的复读循环
        beam_size=beam,
        initial_prompt=initial_prompt or None,
    )
    total = info.duration or 0.0
    md_lines, txt_lines = [f"# {stem}\n"], []
    for seg in segments:
        text = seg.text.strip()
        if not text:
            continue
        md_lines.append(f"[{hms(seg.start)}] {text}")
        txt_lines.append(text)
        pct = f"{seg.end / total * 100:5.1f}%" if total else "  ?  "
        print(f"\r  {pct} {hms(seg.end)}/{hms(total)}", end="", flush=True)
    if not txt_lines:
        print(f"\n[warn] {stem} 没识别出任何语音（是不是没音轨？）", file=sys.stderr)
        return 0
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / f"{stem}.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    (outdir / f"{stem}.txt").write_text("\n".join(txt_lines) + "\n", encoding="utf-8")
    print(f"\r  done {len(txt_lines)} 行 -> {stem}.md / .txt　（覆盖到 {hms(total)}）")
    return len(txt_lines)


def collect(inputs: list[str]) -> list[Path]:
    files: list[Path] = []
    for raw in inputs:
        p = Path(raw)
        if p.is_dir():
            files += sorted(f for f in p.rglob("*") if f.is_file() and f.suffix.lower() in MEDIA_EXTS)
        elif p.is_file():
            if p.suffix.lower() in MEDIA_EXTS:
                files.append(p)
            else:
                print(f"[warn] 不是媒体文件，跳过：{p.name}", file=sys.stderr)
        else:
            print(f"[warn] 路径不存在：{raw}", file=sys.stderr)
    return files


def main() -> int:
    if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="*", help="视频/音频文件或目录")
    ap.add_argument("-o", "--outdir", default="transcripts")
    ap.add_argument("--model", help=f"默认 GPU {MODEL_GPU} / CPU {MODEL_CPU}")
    ap.add_argument("--device", choices=["auto", "cuda", "cpu"], default="auto")
    ap.add_argument("--language", default="zh", help="'auto' 自动检测（默认 zh）")
    ap.add_argument("--beam", type=int, default=5)
    ap.add_argument("--cpu-threads", type=int)
    ap.add_argument("--initial-prompt", help="提示词：把本课专名塞进去能明显减少同音错字")
    ap.add_argument("--force", action="store_true", help="重做已有转录")
    ap.add_argument("--check", action="store_true", help="只自检：能不能加载模型并跑一帧")
    args = ap.parse_args()

    outdir = Path(args.outdir)
    language = None if args.language == "auto" else args.language

    if args.check:
        device, ctype = pick_device(args.device)
        model, name, device = load_model(args.model, device, ctype, args.cpu_threads)
        import numpy as np
        model.transcribe(np.zeros(16000, dtype=np.float32), beam_size=1, language=language)
        print(f"[ok] {name} on {device}/{ctype} 可以转写")
        return 0

    files = collect(args.inputs)
    if not files:
        ap.error("没有可转写的文件（给出文件或目录）")
    todo = [f for f in files if args.force or not (outdir / f"{f.stem}.md").exists()]
    if not todo:
        print(f"[info] 无需处理：{len(files)} 个文件都已经转写过（{outdir}/）")
        return 0

    device, ctype = pick_device(args.device)
    model, name, device = load_model(args.model, device, ctype, args.cpu_threads)
    print(f"[info] {len(files)} 个文件，已跳过 {len(files) - len(todo)} 个，待转写 {len(todo)} 个")
    started = time.time()
    for i, f in enumerate(todo, 1):
        print(f"\n[{i}/{len(todo)}] {f.name}", flush=True)
        t0 = time.time()
        transcribe_one(model, f, outdir, language, args.beam, args.initial_prompt)
        print(f"  用时 {hms(time.time() - t0)}")
    print(f"\n[done] {len(todo)} 个，总用时 {hms(time.time() - started)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
