# Third-Party Notices

AX Meeting 本身以 MIT License 发布（见 `LICENSE`）。项目运行时依赖以下开源项目、
模型和工具，感谢这些项目的作者和维护者。

> 说明：模型权重不随本仓库分发。请从 Hugging Face / ModelScope 下载，并遵守对应
模型卡中的 License 和使用条款。下表中的 License 以各项目仓库/模型页为准。

## 模型

| 组件 | 用途 | License / 来源 |
|---|---|---|
| [Qwen3-ASR-1.7B](https://huggingface.co/AXERA-TECH/Qwen3-ASR-1.7B-AX8860-llama.cpp) | 实时语音识别 / 字幕 | Apache-2.0，见模型卡 |
| [Qwen3.5-4B](https://huggingface.co/AXERA-TECH/Qwen3.5-4B-AX8860-llama.cpp) | 会议纪要生成 | Apache-2.0，见模型卡 |
| [MOSS-Transcribe-Diarize-0.9B](https://huggingface.co/AXERA-TECH/MOSS-Transcribe-Diarize-0.9B-AX8860-llama.cpp) | 转写 + 说话人分离 + 时间戳 | 见模型卡 |
| [CAM++](https://modelscope.cn/models/iic/speech_campplus_sv_zh-cn_16k-common) | 跨切片说话人匹配 | 见模型页 |
| [Qwen3](https://github.com/QwenLM/Qwen3) | 基座模型系列 | Apache-2.0 |
| [MOSS](https://github.com/OpenBMB/MOSS) | MOSS 基座模型 | Apache-2.0 |

## 推理与运行时

| 组件 | 用途 | License |
|---|---|---|
| [llama.cpp](https://github.com/ggml-org/llama.cpp) | GGUF 模型推理服务 | MIT |
| [FastAPI](https://github.com/fastapi/fastapi) | HTTP / WebSocket API | MIT |
| [Uvicorn](https://github.com/encode/uvicorn) | ASGI server | BSD-3-Clause |
| [Starlette](https://github.com/encode/starlette) | ASGI / WebSocket | BSD-3-Clause |
| [PyTorch](https://github.com/pytorch/pytorch) | VAD / CAM++ embedding | BSD-3-Clause |
| [ModelScope](https://github.com/modelscope/modelscope) | CAM++ pipeline | Apache-2.0 |
| [Silero VAD](https://github.com/snakers4/silero-vad) | 语音活动检测 | MIT |
| [scikit-learn](https://github.com/scikit-learn/scikit-learn) | 谱聚类 | BSD-3-Clause |
| [NumPy](https://github.com/numpy/numpy) | 数值计算 | BSD-3-Clause |
| [SciPy](https://github.com/scipy/scipy) | 重采样 | BSD-3-Clause |
| [soundfile](https://github.com/bastibe/python-soundfile) | 音频读写 | BSD-3-Clause |

## 前端与工具

| 组件 | 用途 | License |
|---|---|---|
| [marked](https://github.com/markedjs/marked) | Markdown 渲染 | MIT |
| [DOMPurify](https://github.com/cure53/DOMPurify) | Markdown 安全过滤 | Apache-2.0 OR MPL-2.0 |
| [tempmon](https://github.com/AXERA-TECH/tempmon) | 板端设备监控 | MIT |
| [ax-model-manager](https://github.com/AXERA-TECH/ax-model-manager) | 模型启动/管理 | MIT |
| [VoxWeft.axera](https://github.com/BUG1989/VoxWeft.axera) | UI 风格参考 | 见仓库 |

## 说明

- 本仓库只包含 AX Meeting 的应用代码、前端静态资源和部署脚本。
- `models/campplus/` 中的 CAM++ 权重不纳入 Git；新机器请通过
  `scripts/fetch-models.sh` 或 ModelScope 下载。
- 如果你是模型作者并希望更新上表信息，欢迎提 Issue / PR。
