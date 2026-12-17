# 安装与运行

## 一句话

**不装任何东西也能用**：`probe.py`、`pdf_pages.py`（不切块时）、`subfix.py`、`index.py`、`check.py` 全是标准库，只需要 Python 3.9+。
**只有本地转写 `asr.py` 需要一个包**：`faster-whisper`。

```bash
python --version          # 3.9+
python -c "import faster_whisper"   # 只有要转写视频才需要
```

缺什么就把命令给用户，**不要静默安装**。

## 装 faster-whisper（只在视频没有字幕轨时需要）

### Windows（独立环境，推荐）

```powershell
py -3.12 -m venv .venv-asr
.\.venv-asr\Scripts\python.exe -m pip install --upgrade pip
.\.venv-asr\Scripts\python.exe -m pip install faster-whisper
# GPU 需要 cuBLAS（不用装整个 CUDA Toolkit）：
.\.venv-asr\Scripts\python.exe -m pip install nvidia-cublas-cu12
# 可选：切块/缩放照片
.\.venv-asr\Scripts\python.exe -m pip install pillow
```

- 如果 `python -m venv` 报 `ensurepip` 失败（有些托管 Python 是这样）：
  ```powershell
  py -3.12 -m venv --without-pip .venv-asr
  py -3.12 -m pip --python .venv-asr\Scripts\python.exe install faster-whisper pillow
  ```
- 如果系统里是 PEP 668 托管的 Python（`externally-managed-environment`）：**必须用 venv**，不要 `--break-system-packages`。
- 如果 pip 报 `Permission denied` 而指向临时目录：把 `TEMP`/`TMP` 设到有写权限的目录再装，或换一台普通终端装。
- `ffmpeg` 不用装：faster-whisper 自带 PyAV 解码 mp4/mkv。
- 自检：`python scripts/asr.py --check`。

### Linux

```bash
python3 -m venv .venv-asr && source .venv-asr/bin/activate
pip install faster-whisper pillow
# NVIDIA 机器：
pip install nvidia-cublas-cu12 nvidia-cudnn-cu12
export LD_LIBRARY_PATH=$(python -c "import os,nvidia.cublas.lib as c;print(os.path.dirname(c.__file__))"):$LD_LIBRARY_PATH
```

## 模型权重（首次 ~1.6G，GPU 用 large-v3-turbo）

- 默认缓存到 `~/.cache/huggingface`；建议把 `HF_HOME` 指到大盘。
- **国内**：镜像 + 关 Xet，两件事都要做：
  ```powershell
  $env:HF_ENDPOINT='https://hf-mirror.com'; $env:HF_HUB_DISABLE_XET='1'; $env:HF_HOME='D:\hf'
  ```
  ```bash
  export HF_ENDPOINT=https://hf-mirror.com HF_HUB_DISABLE_XET=1 HF_HOME=/data/hf
  ```
- 下不下来就 `--model small --device cpu`（慢，但能跑）。

## 装到某个 agent（可选）

- **DSH / Claude Code / Codex**：把整个 `math-course-summary/` 目录拷进你的 skills 目录（或直接放在工作区，让 agent 读 `SKILL.md`）。
- 不装也行：`SKILL.md` 本质就是一份工作流文档，丢给任何能读文件、能跑命令的 agent 就能用。
- `$SKILL_DIR` = SKILL.md 所在的目录；课程根目录用 `--root` 传，脚本里没有绝对路径。

## 第一次跑

```bash
# 1) 把素材（视频 / 照片 PDF）放进一个文件夹，假设叫 素材/
python scripts/probe.py 素材/ --root 课程 --json      # 盘点 + 生成素材清单

# 2) 取字（有字幕轨就先抽字幕轨；否则）
python scripts/asr.py 素材/ -o 课程/transcripts

# 3) 照片 PDF → 页图（需要切块就加 --tile 2x2，需 Pillow）
python scripts/pdf_pages.py 素材/题目.pdf -o 课程/images/题目 --tile 2x2

# 4) 之后照 SKILL.md 阶段 4–8：逐讲总结 → 方法登记 → 总览 → 校验
```

## 目录一览

```
math-course-summary/
├── SKILL.md                 工作流 + 硬规则（agent 读这个就会干）
├── INSTALL.md               本文件
├── prompts/
│   ├── 01-单讲总结.md
│   ├── 02-方法登记.md
│   ├── 03-总览合并.md
│   ├── 04-照片识图.md
│   └── 05-字幕纠错.md
├── scripts/
│   ├── probe.py             素材盘点（时长/分辨率/音轨/字幕轨/PDF页数）
│   ├── pdf_pages.py         照片 PDF → JPEG 页（+可选切块/缩放）
│   ├── asr.py               本地转写 → 带时间戳字幕
│   ├── subfix.py            同音错字确定性替换（内部步骤）
│   ├── index.py             方法索引：ingest / render / check
│   └── check.py             笔记机械校验（LaTeX/时间戳/编号/覆盖度）
├── references/
│   ├── 标注与证据规则.md
│   ├── LaTeX记法规范.md
│   └── 故障处理.md
└── templates/
    ├── 单讲模板.md
    ├── 方法索引模板.json
    └── 交付报告模板.md
```
