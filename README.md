# AX Meeting

[![CI](https://github.com/AXERA-TECH/ax-meeting/actions/workflows/ci.yml/badge.svg)](https://github.com/AXERA-TECH/ax-meeting/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/AXERA-TECH/ax-meeting)](https://github.com/AXERA-TECH/ax-meeting/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

> 跑在 AX8860 板端的 AI 会议纪要：实时字幕 + 说话人分离 + 会议纪要 + SRT 字幕导出，
> 全部服务都在板子上，不依赖云服务。

![AX Meeting 演示](docs/images/demo.gif)

## 这是什么

AX Meeting 是一套面向会议/访谈场景的端侧 AI 会议记录系统。浏览器打开板子 IP，
就可以上传录音或直接开会：

- **实时字幕**：Qwen3-ASR 每 2 秒出字，MOSS 每 20 秒回填说话人，滚动摘要每 60 秒更新
- **最终转写**：MOSS 输出「文本 + 说话人 + 时间戳」，长音频自动切片
- **会议纪要**：Qwen3.5-4B 生成摘要 / 行动项 / 待确认
- **字幕导出**：SRT（带说话人标签）、完整 Markdown、纯文本
- **历史会议**：上传任务和实时会议都自动入库，可回看 / 导出
- **设备状态**：CPU / NPU / OS 内存 / CMM 内存 / SoC 温度 / DDR 带宽

### 界面

<p align="center">
  <img src="docs/images/live.png" width="49%" alt="实时字幕">
  <img src="docs/images/summary.png" width="49%" alt="会议纪要">
</p>
<p align="center">
  <img src="docs/images/device.png" width="49%" alt="设备状态">
  <img src="docs/images/history.png" width="49%" alt="历史会议">
</p>

## 架构

```text
浏览器（麦克风 / 上传音频）
  │ HTTP 8095 / HTTPS 8096
  ▼
AX8860 板端
  ├─ ax-meeting（FastAPI + Web UI）
  │    ├─ 实时字幕：Qwen3-ASR 2s + MOSS 20s + Qwen3.5-4B 60s
  │    ├─ 上传转写：MOSS 长音频切片 + CAM++ 跨片 speaker 匹配
  │    └─ 纪要 / SRT / 历史 / 设备状态
  ├─ MOSS-Transcribe-Diarize（18085）
  ├─ Qwen3-ASR-1.7B（18081）
  └─ Qwen3.5-4B（18082）
```

| 模块 | 作用 | 端口 |
|---|---|---:|
| ax-meeting | Web UI、任务队列、WebSocket、字幕/纪要 API | 8095 / 8096 |
| MOSS-Transcribe-Diarize | 转写 + 说话人 + 时间戳 | 18085 |
| Qwen3-ASR-1.7B | 实时语音识别 / 字幕 | 18081 |
| Qwen3.5-4B | 会议纪要 | 18082 |
| tempmon | 板端 CPU/NPU/内存/温度监控 | 8080 |

实时会议链路：

```text
浏览器麦克风 → AudioWorklet(16kHz PCM16) → WebSocket /ws/meeting
  → Silero VAD 门控 → 2s 分块 Qwen3-ASR
  → 每 20s MOSS 回填最近 60s 的说话人
  → 每 60s Qwen3.5-4B 滚动摘要
  → 结束时 MOSS 最终稿 + 4B 纪要
```

上传模式链路：

```text
音频 → 重采样/分段 → MOSS（>8min 自动切片）
  → CAM++ 跨片 speaker 匹配 → 转写 + 说话人
  → Qwen3.5-4B 纪要 → 历史 / SRT
```

## 安装与使用

### 环境要求

- AX8860 / AX8860P 开发板，Debian，16GB+ 内存，建议 48GB CMM
- Python 3.10+
- 板端已启动 MOSS / Qwen3-ASR / Qwen3.5-4B（端口 18085 / 18081 / 18082）
- 浏览器实时会议需要 HTTPS（自签名证书即可）

模型获取：

- [AXERA-TECH AX8860 llama.cpp Collection](https://huggingface.co/collections/AXERA-TECH/ax8860-llamacpp)
- [MOSS-Transcribe-Diarize-0.9B-AX8860-llama.cpp](https://huggingface.co/AXERA-TECH/MOSS-Transcribe-Diarize-0.9B-AX8860-llama.cpp)
- [Qwen3-ASR-1.7B-AX8860-llama.cpp](https://huggingface.co/AXERA-TECH/Qwen3-ASR-1.7B-AX8860-llama.cpp)
- [Qwen3.5-4B-AX8860-llama.cpp](https://huggingface.co/AXERA-TECH/Qwen3.5-4B-AX8860-llama.cpp)

### 板端一键安装（推荐）

从仓库克隆安装：

```bash
git clone https://github.com/AXERA-TECH/ax-meeting.git
cd ax-meeting
bash scripts/install-board.sh
```

或从 [GitHub Releases](https://github.com/AXERA-TECH/ax-meeting/releases) 下载发布包后解压安装：

```bash
tar -xzf ax-meeting-<version>.tar.gz
cd ax-meeting-<version>
bash scripts/install-board.sh
```

> 默认通过国内镜像安装 Python 依赖；海外或自定义源可通过 `PIP_INDEX_URL=https://pypi.org/simple bash scripts/install-board.sh` 覆盖。

脚本会自动：

1. 创建 `.venv`，安装 CPU 版 PyTorch 和依赖
2. 生成自签名 HTTPS 证书（SAN 为板子 IP）
3. 注册并启动 `ax-meeting.service`（8095）和 `ax-meeting-https.service`（8096）

安装完成后访问：

```text
HTTP : http://<BOARD_IP>:8095/
HTTPS: https://<BOARD_IP>:8096/
```

> 首次打开 HTTPS 会提示自签名证书，选择「高级 → 继续前往」，然后允许麦克风。

### 手动安装（开发机）

```bash
cd ax-meeting
python3 -m venv .venv
source .venv/bin/activate
pip install -U pip

# CPU 版 torch（CAM++ / Silero VAD 依赖）
pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements.txt
```

### 启动

```bash
cd ax-meeting
source .venv/bin/activate
OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4 \
AX_ASR_CHUNK_SECONDS=5 \
AX_ASR_BASE=http://127.0.0.1:18081 \
AX_LLM_BASE=http://127.0.0.1:18082 \
AX_MOSS_BASE=http://127.0.0.1:18085 \
AX_USE_MOSS=1 \
uvicorn app.main:app --host 0.0.0.0 --port 8095
```

HTTPS（实时会议）：

```bash
AX_PUBLIC_IP=<BOARD_IP> bash scripts/run-https.sh
```

### 使用

#### 上传音频

1. 打开 `http://<BOARD_IP>:8095/`
2. 选择 WAV / FLAC / OGG / MP3 / M4A / AAC / WEBM（最大 200MB，M4A/AAC/WEBM 通过 ffmpeg 解码），说话人数量可选「自动」或 2–5 人
3. 点「开始分析」
4. 完成后点「查看纪要」
5. 「导出」下载纯文本，「导出 SRT」下载字幕，「导出完整 Markdown」下载纪要 + 转写

#### 实时会议

1. 打开 `https://<BOARD_IP>:8096/`
2. 点「开始会议」，允许麦克风
3. 说话，实时字幕每 2s 更新；每 20s 回填说话人；每 60s 更新滚动摘要
4. 点「结束会议」→ 生成最终稿 + 纪要 → 自动保存到「历史」
5. 可点「字幕」按钮显示/隐藏字幕舞台

### API

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/meetings` | 上传音频，`file` + `num_speakers` |
| POST | `/api/meetings/from-sample` | 用内置示例建任务 |
| GET | `/api/meetings/{job_id}` | 查询任务状态/结果 |
| GET | `/api/meetings/{job_id}/transcript` | 获取转写 |
| GET | `/api/meetings/{job_id}/summary` | 获取纪要 |
| GET | `/api/meetings/{job_id}/subtitles` | 下载 SRT 字幕 |
| GET | `/api/history` | 历史会议列表 |
| GET | `/api/history/{job_id}` | 历史会议详情 |
| DELETE | `/api/history/{job_id}` | 删除历史会议 |
| GET | `/api/history/{job_id}/subtitles` | 历史 SRT 字幕 |
| GET | `/api/device` | 设备状态（代理 tempmon） |
| GET | `/api/health` | 检查 MOSS / ASR / LLM 服务 |
| WS | `/ws/meeting` | 实时会议：PCM16 上行，字幕/纪要下行 |

```bash
curl -F file=@meeting.wav -F num_speakers=2 http://<BOARD_IP>:8095/api/meetings
curl http://<BOARD_IP>:8095/api/meetings/<job_id>
curl -O http://<BOARD_IP>:8095/api/meetings/<job_id>/subtitles
```

### 配置

| 变量 | 默认 | 说明 |
|---|---|---|
| `AX_ASR_BASE` | `http://127.0.0.1:18081` | Qwen3-ASR 地址 |
| `AX_LLM_BASE` | `http://127.0.0.1:18082` | Qwen3.5-4B 地址 |
| `AX_MOSS_BASE` | `http://127.0.0.1:18085` | MOSS 地址 |
| `AX_DEVICE_BASE` | `http://127.0.0.1:8080` | tempmon 地址 |
| `AX_USE_MOSS` | `1` | 优先使用 MOSS；0 回退 ASR+CAM++ |
| `AX_MOSS_CHUNK_SECONDS` | `480` | 长音频切片长度（8 分钟） |
| `AX_MOSS_SPEAKER_MATCH_THRESHOLD` | `0.65` | 跨片 speaker 匹配阈值 |
| `AX_MOSS_SPEAKER_MATCH_SAMPLES` | `5` | 每个切片/说话人采样段数 |
| `AX_MOSS_LIVE_INTERVAL` | `20` | 实时 MOSS 回填间隔（秒） |
| `AX_SUMMARY_INTERVAL` | `60` | 实时滚动摘要间隔（秒） |
| `AX_LIVE_CHUNK_SECONDS` | `2` | 实时 ASR 分块秒数 |
| `AX_MAX_UPLOAD_MB` | `200` | 上传大小限制 |
| `AX_SKIP_WARMUP` | `0` | 设为 `1` 可跳过启动时后台预热 CAM++/VAD（适合开发/CI） |

完整配置和开发记录见 [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)。

## 性能

板端实测（AX8860，MOSS/ASR/4B 常驻）：

| 音频 | 时长 | MOSS | 纪要 | 总计 | 说话人 |
|---|---:|---:|---:|---:|---|
| 2 人（中/英） | 34s | 2.07s | 2.23s | **4.35s** | S01/S02 |
| 2 人（中/英） | 20.75min | 128.71s | 9.15s | **138.82s** | S01/S02 |
| 2 人（中/英） | 60min | 377.16s | 16.99s | **398.74s** | S01/S02 |

CMM 峰值 **36.31 GiB / 48 GiB**（含板上 35B 任务）。

## 关联项目

| 项目 | 说明 |
|---|---|
| [ax-model-manager](https://github.com/AXERA-TECH/ax-model-manager) | 板端模型启动/管理平台 |
| [tempmon](https://github.com/AXERA-TECH/tempmon) | 板端 CPU/NPU/内存/温度监控 |
| [AX8860 llama.cpp Collection](https://huggingface.co/collections/AXERA-TECH/ax8860-llamacpp) | 模型与启动脚本 |
| [MOSS-Transcribe-Diarize-0.9B](https://huggingface.co/AXERA-TECH/MOSS-Transcribe-Diarize-0.9B-AX8860-llama.cpp) | 转写 + 说话人分离 |
| [Qwen3-ASR-1.7B](https://huggingface.co/AXERA-TECH/Qwen3-ASR-1.7B-AX8860-llama.cpp) | 实时语音识别 |
| [Qwen3.5-4B](https://huggingface.co/AXERA-TECH/Qwen3.5-4B-AX8860-llama.cpp) | 会议纪要 |
| [VoxWeft.axera](https://github.com/BUG1989/VoxWeft.axera) | UI 风格参考 |

## License 与致谢

### License

AX Meeting 应用代码以 [MIT License](LICENSE) 发布。

模型权重不随本仓库分发，请从 Hugging Face / ModelScope 下载，并遵守对应模型卡中的
License 和使用条款。第三方组件的 License 和来源见
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

### 致谢

感谢以下项目：

- [llama.cpp](https://github.com/ggml-org/llama.cpp)
- [Qwen3 / Qwen3.5](https://github.com/QwenLM/Qwen3)
- [MOSS](https://github.com/OpenBMB/MOSS)
- [CAM++ / ModelScope](https://modelscope.cn/models/iic/speech_campplus_sv_zh-cn_16k-common)
- [Silero VAD](https://github.com/snakers4/silero-vad)
- [FastAPI](https://github.com/fastapi/fastapi)
- [PyTorch](https://github.com/pytorch/pytorch)
- [marked](https://github.com/markedjs/marked) / [DOMPurify](https://github.com/cure53/DOMPurify)
- [VoxWeft.axera](https://github.com/BUG1989/VoxWeft.axera)（UI 风格参考）

## 项目结构

```text
ax-meeting/
├── app/                 # FastAPI、实时会议、MOSS、字幕、任务队列
├── web/                 # 原生 Web UI（转写/纪要/设备/历史）
├── deploy/              # systemd 服务
├── scripts/             # 安装、启动、模型下载
├── docs/                # 开发记录、截图
├── models/campplus/     # CAM++ 权重（不入 Git）
└── tests/               # 测试音频、pipeline、WebSocket、Playwright
```

## 当前限制

- 实时 ASR 使用固定长度分块，块边界可能切断词语；后续可改为 VAD 分段
- 自动说话人数量基于谱聚类；3 人以上/相似音色建议手动指定
- 纪要暂未做 JSON 结构化解析和 DOCX/PDF 导出
