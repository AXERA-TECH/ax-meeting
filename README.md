# AX Meeting

端侧 AI 会议纪要：**MOSS 转写/说话人分离（AX8860 NPU）+ Qwen3-ASR 实时字幕 + Qwen3.5-4B 纪要**。

上传一段会议音频，或直接在浏览器里开会：

- **实时字幕**：Qwen3-ASR 每 2s 出字，MOSS 每 20s 回填说话人，滚动摘要每 60s 更新
- **最终转写**：MOSS 一次输出「转写 + 说话人 + 时间戳」，长音频自动切片
- **会议纪要**：摘要 / 行动项 / 待确认，同页 Tab 展示
- **字幕导出**：SRT（带说话人标签）、完整 Markdown、纯文本
- **设备状态**：CPU / NPU / OS 内存 / CMM 内存 / SoC 温度 / DDR 带宽
- **历史会议**：实时会议和上传任务都自动入库，可回看 / 导出

## 架构

```text
浏览器（会议 UI）
  │ HTTP / WebSocket
  ▼
AX8860 板端
  ├─ AX Meeting 后端（FastAPI，8095 / 8096）
  │    └─ 音频加载 / 重采样 / 分段
  ├─ MOSS：转写 + 说话人 + 时间戳（18085）
  ├─ ASR：Qwen3-ASR-1.7B（18081，实时字幕 / 回退）
  └─ 纪要：Qwen3.5-4B（18082）
```

三个模型全部常驻，不做动态加载；当前实测 CMM 约 **36 GiB / 48 GiB**（含其他任务）。

> **产品化部署：FastAPI 后端、Web UI、MOSS/ASR/4B 全部运行在同一台 AX8860 板端**，
> 浏览器直接访问板子 IP，不依赖深圳/上海服务器。

## 快速开始

### 1. 安装

板端一键安装（推荐，自动创建 venv、安装 CPU 版 torch、生成自签名证书、注册 systemd 服务）：

```bash
cd /mnt/tangqi/ax-meeting
bash scripts/install-board.sh
```

手动安装：

```bash
cd /home/qtang/workspace/ax-meeting
python3 -m venv .venv
source .venv/bin/activate
pip install -U pip

# CPU 版 torch（CAM++ / Silero VAD 依赖）
pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements.txt
```

> CAM++ 说话人模型已预置在 `models/campplus/`，启动时直接读本地，不联网。
> 新机器如果缺少权重，运行 `scripts/fetch-models.sh` 下载。

### 2. 确认板端服务

| 服务 | 地址 | 说明 |
|---|---|---|
| MOSS-Transcribe-Diarize | `http://10.126.9.246:18085` | systemd `moss-td.service`，开机自启 |
| Qwen3-ASR-1.7B | `http://10.126.9.246:18081` | 实时字幕 / 回退 |
| Qwen3.5-4B | `http://10.126.9.246:18082` | 纪要；18080 当前被 35B 占用 |

> 如果 4B 在 18080，把下面的 `AX_LLM_BASE` 改成 `http://10.126.9.246:18080`。

### 3. 启动

板端已注册 systemd 服务，开机自启：

```bash
systemctl status ax-meeting.service ax-meeting-https.service
systemctl restart ax-meeting.service ax-meeting-https.service
```

手动启动（调试用）：

```bash
cd /home/qtang/workspace/ax-meeting
source .venv/bin/activate
OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4 \
AX_ASR_CHUNK_SECONDS=5 \
AX_ASR_BASE=http://10.126.9.246:18081 \
AX_LLM_BASE=http://10.126.9.246:18082 \
AX_MOSS_BASE=http://10.126.9.246:18085 \
AX_USE_MOSS=1 \
uvicorn app.main:app --host 0.0.0.0 --port 8095
```

打开：

```text
http://10.126.9.246:8095/
```

### 4. HTTPS（实时会议需要）

浏览器麦克风权限要求安全上下文，实时会议走：

```text
https://10.126.9.246:8096/
```

首次打开会提示自签名证书，选择「高级 → 继续前往」，然后允许麦克风。

## 使用

### 上传音频

1. 选择会议音频（WAV / FLAC / OGG / MP3，最大 200MB）。
2. 说话人数量默认「自动」，也可以手动指定 2–5 人。
   - 示例按钮会直接在服务端建任务，不需要下载再上传。
   - 上传自己的文件时会显示上传进度百分比。
3. 点击「开始分析」。
4. 分析过程中，转写会实时出现；MOSS 完成后按 speaker 重排。
5. 完成后点「查看纪要」切换到「会议纪要」Tab（同页，不跳转）。
6. 「导出」下载纯文本转写，「导出 SRT」下载带说话人标签的字幕，
   「导出完整 Markdown」下载纪要 + 转写。

### 实时会议

1. 打开 `https://10.126.9.246:8096/`
2. 点「开始会议」
3. 说话，实时字幕每 2s 左右追加一段，显示当前说话人和时间
4. 每 20s 左右 MOSS 回填一次说话人，字幕从 ASR 临时标签切换为 S01/S02
5. 每 60s 左右滚动摘要更新一次，可在「会议纪要」Tab 查看
6. 点「结束会议」→ MOSS 出最终稿 → 4B 生成纪要 → 自动保存到「历史」

技术链路：

```text
浏览器麦克风
  → AudioWorklet（16kHz PCM16）
  → WebSocket /ws/meeting
  → 服务端 VAD 门控（静音/噪声不送 ASR）
  → 2s 分块 Qwen3-ASR-1.7B
  → partial 事件（实时字幕）
  → 每 20s MOSS 转写最近 60s + CAM++ 跨片 speaker 匹配
  → transcript 事件（speaker 回填）
  → 每 60s Qwen3.5-4B 滚动摘要
  → 结束时 MOSS 最终稿 + 4B 纪要
```

> HTTP 的 `http://10.126.9.246:8095/` 仍可用于上传模式；实时会议必须走 HTTPS 8096。

## API

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/meetings` | 上传音频，`file` + `num_speakers`，返回 `job_id` |
| POST | `/api/meetings/from-sample` | 用内置示例直接建任务（不经浏览器上传） |
| GET | `/api/meetings/{job_id}` | 查询任务状态/结果 |
| GET | `/api/meetings/{job_id}/transcript` | 获取转写 |
| GET | `/api/meetings/{job_id}/summary` | 获取纪要 |
| GET | `/api/meetings/{job_id}/subtitles` | 下载 SRT 字幕 |
| GET | `/api/history` | 历史会议列表 |
| GET | `/api/history/{job_id}` | 历史会议详情 |
| GET | `/api/history/{job_id}/subtitles` | 历史会议 SRT 字幕 |
| GET | `/api/device` | 设备状态（代理 tempmon `/api/stats`） |
| GET | `/api/health` | 检查 ASR / LLM 服务 |
| GET | `/api/config` | 当前配置 |
| WS | `/ws/meeting` | 实时会议：PCM16 音频上行，字幕/纪要事件下行 |

示例：

```bash
curl -F file=@meeting.wav -F num_speakers=2 http://127.0.0.1:8095/api/meetings
curl http://127.0.0.1:8095/api/meetings/<job_id>
curl -O http://127.0.0.1:8095/api/meetings/<job_id>/subtitles
```

## 配置

环境变量：

| 变量 | 默认 | 说明 |
|---|---|---|
| `AX_ASR_BASE` | `http://10.126.9.246:18081` | Qwen3-ASR-1.7B 地址 |
| `AX_LLM_BASE` | `http://10.126.9.246:18080` | Qwen3.5-4B 地址（当前部署用 18082） |
| `AX_MOSS_BASE` | `http://10.126.9.246:18085` | MOSS 转写/说话人服务 |
| `AX_DEVICE_BASE` | `http://10.126.9.246:8080` | tempmon 设备监控地址 |
| `AX_USE_MOSS` | `1` | 是否优先用 MOSS；0 则回退 ASR+CAM++ |
| `AX_MOSS_MAX_SECONDS` | `540` | MOSS 单次上限，超过自动切片 |
| `AX_MOSS_CHUNK_SECONDS` | `480` | 长音频切片长度（8 分钟） |
| `AX_MOSS_SPEAKER_MATCH_THRESHOLD` | `0.65` | 跨片 speaker 匹配阈值 |
| `AX_MOSS_SPEAKER_MATCH_SAMPLES` | `5` | 每个切片/说话人参与 CAM++ 匹配的采样段数 |
| `AX_MOSS_LIVE_INTERVAL` | `20` | 实时会议 MOSS 回填间隔（秒） |
| `AX_MOSS_LIVE_WINDOW` | `60` | 实时会议 MOSS 回填窗口（秒） |
| `AX_SUMMARY_INTERVAL` | `60` | 实时会议滚动摘要间隔（秒） |
| `AX_LIVE_CHUNK_SECONDS` | `2` | 实时 ASR 分块秒数 |
| `AX_LIVE_DIARIZE_INTERVAL` | `15` | 实时说话人分离间隔（回退模式） |
| `AX_ASR_CHUNK_SECONDS` | `15` | 上传模式 ASR 分块秒数；Demo 用 5s |
| `AX_LIVE_VAD_THRESHOLD` | `0.5` | 实时会议 Silero VAD 概率阈值 |
| `AX_LIVE_SPEECH_RATIO` | `0.15` | 实时会议每个 chunk 的最低语音比例 |
| `AX_LIVE_MIN_SPEECH_SECONDS` | `0.3` | 实时会议每个 chunk 最少语音秒数 |
| `AX_LIVE_MIN_RMS` | `0.0005` | 实时会议最低 RMS，过滤静音 |
| `AX_MAX_UPLOAD_MB` | `200` | 上传大小限制 |
| `AX_MEETING_DATA_DIR` | `./data` | 上传/历史/数据目录 |

## 实测

### 上传模式

| 音频 | 时长 | MOSS | 纪要 | 总计 |
|---|---:|---:|---:|---:|
| 3 人（中/英/日） | 56.2s | 4.44s | 2.67s | **7.19s** |
| 2 人（中/英） | 5.18min | 30.15s | 3.49s | **33.70s** |
| 2 人（中/英） | 20.75min | 130.78s | 9.04s | **140.63s** |
| 2 人（中/英，板端） | 20.75min | 128.71s | 9.15s | **138.82s** |
| 2 人（中/英） | 30min | 194.93s | 11.48s | **206.62s** |
| 2 人（中/英，板端） | 60min | 377.16s | 16.99s | **398.74s** |

### 实时会议

| 场景 | 结果 |
|---|---|
| 34s / 2 人 | 2s ASR 字幕 17 段；20s MOSS 回填后 2 speakers；滚动摘要 275 字 |
| 90s / 2 人 | 多轮 transcript 更新 9/10/9/15 turns；滚动摘要 275/245 字；done 15 turns |
| 浏览器假麦克风 | 实时字幕、结束纪要、SRT 下载、设备/历史页全部通过，无 console error |

测试条件：ASR 2s 分块、Qwen3-ASR-1.7B + Qwen3.5-4B + MOSS 常驻、宿主 CPU 跑 CAM++。

## 项目结构

```text
ax-meeting/
├── app/
│   ├── main.py          # FastAPI 入口 / API / WebSocket
│   ├── streaming.py     # 实时会议（2s ASR + 20s MOSS + 60s 摘要）
│   ├── moss.py          # MOSS 客户端 / 切片 / 跨片 speaker 匹配
│   ├── subtitles.py     # SRT 生成
│   ├── pipeline.py      # 上传模式：MOSS/ASR + diarization + align + summary
│   ├── diarization.py   # Silero VAD + CAM++ + 谱聚类
│   ├── align.py         # ASR / speaker 时间对齐
│   ├── summary.py       # Qwen3.5-4B 纪要
│   ├── jobs.py          # 任务队列 + 历史入库
│   ├── audio.py         # 加载 / 重采样 / 分块
│   └── config.py        # 环境变量配置
├── models/campplus/     # CAM++ 说话人模型（权重不入 Git）
├── web/
│   ├── index.html       # 4 个 Tab：转写 / 纪要 / 设备 / 历史
│   ├── app.js           # 实时字幕 / SRT / 导出 / 设备 / 历史
│   ├── pcm-worklet.js   # 麦克风 PCM16 采集
│   ├── style.css
│   └── vendor/          # marked + DOMPurify（本地）
├── deploy/moss-td.service
├── scripts/run.sh       # HTTP 启动
├── scripts/run-https.sh # HTTPS 启动
├── scripts/fetch-models.sh
├── tests/               # 测试音频 / pipeline / WS / Playwright
└── docs/DEVELOPMENT.md  # 开发记录
```

## 当前限制

- ASR 使用固定长度分块，块边界可能切断词语；后续改为 VAD 分段。
- 自动说话人数量基于谱聚类特征间隙；3 人以上/相似音色可能少分，可手动指定 2–5 人兜底。
- MOSS 长音频切片目前无 overlap，极端情况可能切词；可加 1–2s overlap 或 VAD 边界。
- 纪要页用 marked + DOMPurify 渲染 Markdown；暂未做 JSON 结构化解析。

## 下一步

- [ ] VAD 分段 ASR，改善说话人对齐和断句
- [ ] MOSS 切片 overlap / VAD 边界
- [ ] 纪要导出 DOCX / PDF
- [ ] 多用户 / 鉴权 / 任务持久化
- [ ] 字幕样式（字号、双语、说话人颜色）可配置

## 致谢

UI 风格参考 [VoxWeft.axera](https://github.com/BUG1989/VoxWeft.axera)。
