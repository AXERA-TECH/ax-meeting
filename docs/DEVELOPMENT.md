# AX Meeting 开发记录

## 2026-12-09

### 目标

客户评估「AI 会议系统」场景。方案：

```text
Qwen3-ASR-1.7B（板端 NPU）
  + CPU 说话人区分（Silero/webrtcvad + Resemblyzer + 聚类）
  + Qwen3.5-4B 纪要（板端 NPU）
```

ASR 和 4B 同时常驻，不做模型切换。

### 已完成

- [x] 项目骨架：FastAPI + 原生 Web UI
- [x] 音频加载 / 重采样 / 分块
- [x] Qwen3-ASR-1.7B 客户端（`/v1/chat/completions` + `input_audio`）
- [x] CPU 说话人区分（Silero VAD + CAM++（ModelScope）+ 谱聚类）
- [x] 自动说话人数量（谱特征间隙，1/2 人正确；3 人以上建议手动指定）
- [x] ASR / speaker 时间对齐 + 合并
- [x] Qwen3.5-4B 纪要（支持长文本 map-reduce）
- [x] 任务队列 + 进度查询 API
- [x] 会议 UI：上传、实时转写、说话人标签、导出/复制
- [x] 同页 Tab 纪要（marked + DOMPurify 渲染 Markdown，不跳转）
- [x] 2 说话人测试音频 + 端到端验证

### 实测

测试音频：34s，2 说话人（中文 + 英文）。

| 阶段 | 耗时 |
|---|---:|
| ASR | 2.96s |
| 说话人区分 | 0.86s |
| 纪要 | 3.00s |
| **总计** | **5.97s** |

结果：2 位说话人，转写 + 结构化纪要正常。

### 踩坑记录

1. **PyTorch 线程爆炸**：uvicorn 里 Resemblyzer 默认用满 128 核，diarization 卡住。
   - 处理：`OMP_NUM_THREADS=4`、`torch.set_num_threads(4)`、`torch.set_num_interop_threads(1)`。
2. **自动说话人数量**：第一版 silhouette / eigen-gap 在 2 说话人样本上分别估成 5 / 1。
   - 处理：改用余弦距离阈值 0.5 的 `AgglomerativeClustering(n_clusters=None, distance_threshold=0.5)`；
     1/2/3 人样本分别识别为 1/2/3，UI 默认「自动」。
3. **ASR 分块边界**：5s 固定分块会切断词语、混合相邻说话人。
   - 处理：Demo 用 5s；后续改 VAD 分段。
4. **CPU 与 NPU 并行**：ASR 在板端、diarization 在宿主 CPU，可并行；两个 NPU 模型常驻 CMM 9.68 GiB。

### 下一步

- [ ] VAD 分段 ASR
- [ ] MOSS adapter
- [ ] 实时录音 / 流式字幕
- [ ] 长音频（30/60 分钟）压测

### 5 分钟长音频测试

测试音频：310.7s（5.18 min），2 说话人，2 人。

| 阶段 | 耗时 |
|---|---:|
| ASR（63 个 5s chunk） | 27.33s |
| 说话人区分 | 2.53s |
| 纪要 | 6.15s |
| **总计** | **33.51s** |

结果：2 位说话人，19 段转写，UNKNOWN 0 段。

### 修复

- ASR chunk 落在 diarization 间隙时，改为继承最近说话人，避免 `UNKNOWN`。
- 说话人数量改为手动选择 2–5 人；自动估计在 Resemblyzer 上不稳定，暂不开放。

### 自动说话人数量

| 样本 | 真实人数 | 自动识别 |
|---|---:|---:|
| 1 人 | 1 | 1 |
| 2 人 | 2 | 2 |
| 3 人 | 3 | 3 |

方法：Silero VAD → Resemblyzer embedding → 余弦距离层次聚类（`distance_threshold=0.5`）。
阈值可通过 `AX_DIARIZATION_DISTANCE_THRESHOLD` 调整。

### 实时转写 / 独立纪要页

- 后端在 ASR 每 chunk 完成后通过 `partial.asr_segments` 增量更新。
- 前端 500ms 轮询，边识别边追加转写；说话人分离完成后用 `partial.transcript` 重排为 speaker 视图。
- 纪要独立页面 `summary.html`，用本地 vendored `marked` + `DOMPurify` 渲染 Markdown。
- 实测 34s / 2 人：0.7s 出第一段 ASR，约每 0.4s 增加一段；3.1s 完成 speaker 重排；7.0s 纪要完成。

### 同页 Tab

- 主页面改为「实时转写 / 会议纪要」两个 Tab。
- 「查看纪要」只切换 Tab，不再跳转 `summary.html`。
- 纪要 Tab 在生成过程中显示进度，完成后用 marked + DOMPurify 渲染 Markdown。
- `summary.html` 保留为可选的独立分享页。

### 实时会议浏览器 Demo

- 新增 `/ws/meeting` WebSocket：
  - 客户端发送 16kHz PCM16 帧（0.5s）。
  - 服务端每 2s 做一次 Qwen3-ASR 分块转写，发 `partial` 事件。
  - 每 20s 用 MOSS 对最近 60s 做一次说话人回填（早期版本为 15s Resemblyzer），发 `transcript` 事件。
  - 客户端发 `stop` 后，服务端做最终转写/说话人分离/Qwen3.5-4B 纪要，发 `summary` + `done`。
- 前端新增：
  - `AudioWorklet` 采集麦克风，16kHz PCM16，0.5s 一帧。
  - 「开始会议 / 结束会议」按钮、录音状态、音量条。
  - 实时字幕先显示未分 speaker 的 ASR，收到 `transcript` 后按 speaker 重排。
- HTTPS：
  - 浏览器 `getUserMedia` 要求安全上下文。
  - `scripts/run-https.sh` 生成自签名证书（SAN 含 10.126.35.46），在 8096 端口提供 HTTPS。
  - 上传模式仍走 HTTP 8095。
- WebSocket 测试：
  - 34s / 2 人音频，partial 每 2s 一段，transcript 2 speakers，summary + done 正常。
  - HTTP 和 HTTPS 两条链路都通过。
- 未测项：浏览器真实麦克风（当前环境无浏览器），需要在客户侧用 Chrome/Edge 验证。

### 实时会议 VAD 门控（修复静音幻觉）

问题：点击开始录音后不说话，ASR 仍然输出文本。原因是每 2s chunk 不管有没有语音都送 Qwen3-ASR，模型在静音/噪声上会幻觉。

修复：

- `LiveSession` 增加 Silero VAD 门控；
- 每个 chunk 用 Silero VAD 计算语音比例、语音秒数，并计算 RMS；
- 低于 `AX_LIVE_SPEECH_RATIO`（默认 0.15）、少于 `AX_LIVE_MIN_SPEECH_SECONDS`（0.3s）或 RMS < `AX_LIVE_MIN_RMS`（0.0005）时跳过 ASR。

测试：

| 音频 | 结果 |
|---|---|
| 5s 静音 + 5s 语音 + 5s 静音 | partial 只在 4–10s，0–4s / 10–15s 无输出 |
| 5s 纯静音 | 0 个 partial，0 段转写，summary 为空提示 |

### 说话人模型切换：Resemblyzer → CAM++

- 问题：Resemblyzer 在多线程 PyTorch 下 embedding 不稳定，英文 speaker 会被并入中文。
- 方案：Silero VAD + ModelScope CAM++（`iic/speech_campplus_sv_zh-cn_16k-common`）+ 谱聚类。
- 结果（固定人数）：1 人 → 1，2 人 → 2，3 人 → 3。
- 自动人数：1 人 → 1，2 人 → 2，3 人 → 2（相似音色少分，需手动指定 3）。
- 实时会议：说话人分离在结束时统一做，避免增量聚类漂移；实时阶段只出 ASR 字幕。

### 上传慢的诊断与修复

本机实测：

| 项目 | 结果 |
|---|---:|
| 9.5MB WAV 上传 HTTPS 8096 | 0.08s |
| 9.5MB WAV 上传 HTTP 8095 | 0.04s |
| `/home` 磁盘写入 | 193 MB/s |

结论：服务端和磁盘不是瓶颈，慢在浏览器到服务器的网络路径，或文件本身太大。

修复：

- 示例按钮改为 `POST /api/meetings/from-sample`，服务端直接复制示例建任务，不再「下载到浏览器再上传」。
- 自定义文件上传改用 `XMLHttpRequest`，显示上传进度百分比。
- 长录音建议用 MP3/OGG；1 小时 48kHz 立体声 WAV 约 1.1GB。

### CAM++ 模型预置

- 权重放在 `models/campplus/campplus_cn_common.bin`（27MB，Apache 2.0）。
- 启动时 `SpeakerDiarizer` 优先加载本地目录；本地不存在才回退 ModelScope。
- 启动日志确认：`initiate model from .../models/campplus`，无下载。
- `.bin` 不入 Git；新机器运行 `scripts/fetch-models.sh`。

### MOSS 接入

- 新增 `app/moss.py`：`MossClient` 调 `/v1/chat/completions`，音频 `input_audio`，固定 prompt。
- 解析 `[start][S01]text[end]` 为 `{start, end, speaker, text}`。
- Batch pipeline 优先 MOSS；不可用/超长回退 ASR+CAM++。
- 实时会议：Qwen3-ASR 出实时字幕；结束时 MOSS 出最终带 speaker 的转写；4B 纪要。
- 三模型常驻：MOSS 18085 + ASR 18081 + 4B 18080，CMM 13.79–15.07 GiB，无需切换。

实测：

| 场景 | 结果 |
|---|---|
| 3 人 56s | MOSS 4.44s，纪要 2.67s，总 7.19s，S01/S02/S03 正确 |
| 2 人 5.18min | MOSS 30.15s，纪要 3.49s，总 33.70s，45 段 |
| 实时 34s 结束 | 最终稿 5 段 2 speakers，纪要正常 |
| 三模型并发 | MOSS 2.53s / ASR 2.45s / 4B 0.51s，全部成功 |

### MOSS 长音频切片 + 跨片 speaker 匹配

- `MossClient.transcribe_audio` 按 `AX_MOSS_CHUNK_SECONDS`（默认 480s）切片，逐片请求 MOSS。
- 片内保留 MOSS 的 `S01/S02` 标签；片间用 CAM++ embedding 计算每个 local speaker 的 centroid，与全局 centroid 做余弦匹配（阈值 `AX_MOSS_SPEAKER_MATCH_THRESHOLD=0.65`），映射成全局 `S01/S02/...`。
- 20.75 分钟音频（5 分钟样本重复 4 次）实测：

| 项目 | 结果 |
|---|---:|
| 切片数 | 3（0–480 / 480–960 / 960–1245s） |
| 全局 speaker | **S01 / S02**（无重复） |
| 转写段数 | 180 |
| MOSS | 130.78s |
| 纪要 | 9.04s |
| 总计 | **140.63s** |

- 上传 API 同样通过：speakers S01/S02，180 turns，total 141.3s。
- 实时结束最终稿：5 turns，2 speakers。
- 三模型常驻 CMM 15.07 GiB。

### MOSS 服务纳管（systemd）

- 新增 `deploy/moss-td.service`，`ExecStart=/bin/sh run.sh -s 18085`。
- 已在上海板安装并 `systemctl enable --now moss-td`，状态 enabled/active，开机自启。
- 三模型常驻 CMM 26.37 GiB（MOSS 16K KV + ASR + 4B），48 GiB 内。
- 字幕需求已确认（见 2026-12-10）：实时模式保留 2s ASR 字幕 + MOSS 回填，结束用 MOSS 出最终稿。

## 2026-12-10

### 字幕需求确认 + 产品化收尾

用户确认「需要字幕」，在已有实时转写基础上补齐字幕体验和产品功能：

#### 实时字幕

- 新增字幕舞台（`#subtitleStage`）：
 - 实时阶段显示最近 3 条字幕，最新一条高亮、带说话人颜色和时间。
 - 2s ASR `partial` 事件立即上屏；每 20s MOSS `transcript` 事件回填 speaker 后替换临时 `ASR` 标签。
 - 「字幕」按钮可显示/隐藏，默认开启；开始会议时自动清空并显示。
- 滚动摘要：每 60s 用 Qwen3.5-4B 对当前转写生成一次，发 `summary` 事件；结束时 MOSS 最终稿 + 4B 完整纪要。
- 实时会议结束自动写入历史（`JobManager.save_live_history`），文件名「实时会议」。

#### 字幕 / 纪要导出

- `app/subtitles.py`：`build_srt()` 生成带说话人标签的 SRT。
- 新增 API：
  - `GET /api/meetings/{job_id}/subtitles`
  - `GET /api/history/{job_id}/subtitles`
  - `GET /api/history`
  - `GET /api/history/{job_id}`
  - `GET /api/device`（代理 tempmon `/api/stats`）
- 前端新增：
  - 「导出 SRT」按钮（转写页）
  - 「导出完整 Markdown」按钮（纪要页，含纪要 + 转写）
  - 「设备状态」Tab（CPU Load / NPU 利用率 / OS 内存 / CMM 内存 / SoC 温度 / DDR 带宽）
  - 「历史」Tab（列表 + 加载历史会议）

#### 端口说明

- 上海板 18080 当前被 `qwen3.6-35b-a3b` 占用，会议服务用 **4B 18082**：

```bash
AX_ASR_BASE=http://10.126.9.246:18081 \
AX_LLM_BASE=http://10.126.9.246:18082 \
AX_MOSS_BASE=http://10.126.9.246:18085 \
AX_USE_MOSS=1 \
uvicorn app.main:app --host 0.0.0.0 --port 8095
```

- 如果 35B 下线、4B 回到 18080，把 `AX_LLM_BASE` 改回 18080 即可。

#### 浏览器端到端（Playwright + Chromium 假麦克风）

`tests/test_ui_playwright.py`：

- Chromium `--use-file-for-fake-audio-capture` 直接喂 `meeting_2spk.wav`，走真实
  `getUserMedia → AudioWorklet → WebSocket` 链路。
- 验证项：实时字幕行数、结束纪要、SRT 下载、设备卡片、历史列表、console 无 error。
- 结果：

| 项目 | 结果 |
|---|---|
| 实时字幕 | 通过，多行滚动 |
| 结束纪要 | 通过 |
| SRT 下载 | `ax-meeting-subtitles.srt`，500 B |
| 设备状态 | 7 张指标卡 |
| 历史 | 8 条记录 |
| console error | 0 |

#### 长会压测

| 音频 | 时长 | 切片数 | 全局 speaker | MOSS | 纪要 | 总计 | CMM 峰值 |
|---|---:|---:|---|---:|---:|---:|---:|
| 30min | 1800s | 4 | S01/S02 | 194.93s | 11.48s | **206.62s** | 36.31 GiB |
| 60min | 3600s | 8 | S01/S02 | 402.06s | 23.77s | **426.18s** | 36.31 GiB |

#### 遗留

- MOSS 长音频切片无 overlap，极端情况可能切词；计划加 1–2s overlap 或 VAD 边界。
- 真实浏览器麦克风 + HTTPS 证书需要在客户侧 Chrome/Edge 再验一次（假麦克风链路已通）。
- 字幕样式（字号、双语、说话人颜色）暂未做成可配置。

### 全部服务上板（产品化部署）

用户确认产品化要求：**所有服务必须跑在 AX8860 开发板上**，不能依赖深圳/上海服务器。

#### 现状确认

| 服务 | 之前位置 | 结论 |
|---|---|---|
| MOSS-Transcribe-Diarize（18085） | 上海板 | 已在板端 |
| Qwen3-ASR-1.7B（18081） | 上海板 | 已在板端 |
| Qwen3.5-4B（18082） | 上海板 | 已在板端 |
| ax-meeting FastAPI + Web UI | **深圳服务器 tmux** | **不符合，已迁移** |

#### 迁移内容

- 代码同步到 `/mnt/tangqi/ax-meeting`（排除 `.venv`、`data`、测试音频）。
- 板端 Python 3.13 venv；CPU 版 `torch 2.9.1+cpu` + `torchaudio 2.9.1`，
  避免 PyPI 默认 CUDA 包（会多下 1GB+ 的 nvidia 依赖）。
- 安装 `websockets`（uvicorn WebSocket 必需，否则 `/ws/meeting` 返回 404）。
- 新增 systemd：
  - `ax-meeting.service`：HTTP 8095（上传 + API）
  - `ax-meeting-https.service`：HTTPS 8096（实时麦克风）
  - 均 `enable --now`，开机自启。
- 新增 `scripts/install-board.sh`：一键 venv + 依赖 + 自签名证书 + systemd。

#### 板端地址

```text
HTTP : http://10.126.9.246:8095/
HTTPS: https://10.126.9.246:8096/
```

#### CAM++ 跨片匹配优化

板端 ARM CPU 跑 CAM++ 很慢：20 分钟音频第一次在板端跑出 **264.15s**
（MOSS 252.64s 中大部分是 CAM++ embedding），而深圳服务器只要 140s。

优化：`MossClient._match_speakers` 不再对每个转写段做 embedding，而是每个
`(chunk, local speaker)` 只采样最多 `AX_MOSS_SPEAKER_MATCH_SAMPLES=5` 段，
用采样段的 embedding 均值做 centroid。

| 音频 | 优化前（板端） | 优化后（板端） |
|---|---:|---:|
| 20.75min / 2 人 | 264.15s | **138.82s** |

结果不变：180 turns，S01/S02。

#### 板端验证

| 项目 | 结果 |
|---|---|
| 34s / 2 人上传 | MOSS 2.07s + 纪要 2.23s = **4.35s**，S01/S02 |
| 20.75min / 2 人上传 | MOSS 128.71s + 纪要 9.15s = **138.82s**，180 turns，S01/S02 |
| 实时会议 WS（34s） | partial 每 2s，transcript 2 speakers，summary 256 字，done 5 turns |
| Playwright 假麦克风 | 实时字幕、结束纪要、SRT 下载、设备/历史页通过，console error = 0 |
| 60min / 2 人 | 见下表 |

| 音频 | 时长 | MOSS | 纪要 | 总计 | CMM 峰值 |
|---|---:|---:|---:|---:|---:|
| 60min（板端） | 3600s | 377.16s | 16.99s | **398.74s** | 36.31 GiB |
