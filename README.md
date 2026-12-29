# 视频制作智能体 · Agent Harness

面向 **知识科普 / 微课生成 / 小故事 / 广告宣传** 的一站式视频制作智能体。输入一段本地素材（mp4 / mov / webm），由嵌入式 agent harness 完成「素材分析 → 分镜策划 → 人工确认 → 中文配音 → HyperFrames HTML 合成 → check/lint 修复 → MP4 渲染」全流程。

> 本项目使用 [HyperFrames](https://hyperframes.heygen.com) 0.10.77 渲染视频，并内嵌可插拔 agent harness（阿里云百炼 qwen-plus 原生 tool-calling、本地模板循环，以及 `codex / opencode / claude / pi` 外部 CLI 适配器）。

---

## 提交物一览

| 提交项 | 状态 | 位置 |
| --- | --- | --- |
| 渲染的视频 | ✅ 已完成 | `outputs/city-not-city-v2.mp4`（edge-tts）、`outputs/city-not-city-bailian.mp4`（百炼 qwen-plus + CosyVoice）、`outputs/city-not-city-opencode.mp4`（opencode CLI + 内嵌 harness） |
| GitHub 公开代码仓库 | ✅ 仓库已整理并提交（推送需 GitHub 账号授权） | 本目录 |
| GitHub 账号名 | ⏳ 需提交者提供并加入项目团队 | — |

两条成品视频参数：41.0 秒、1080×1920 竖屏、30fps、H.264 + AAC。

---

## 架构

```
输入素材 ─┬─▶ probe_material / make_contact_sheet (ffprobe + ffmpeg)
          │
          ▼
┌───────────────────────────────────────────────────────────────┐
│ 嵌入式 Agent Harness（方案一）                                  │
│  ├─ bailian   : qwen-plus 多轮 tool-calling（推荐）             │
│  ├─ local     : 本地场景模板循环（无需 API Key）                 │
│  └─ CLI 适配器: codex / opencode / claude / pi（检测后自动启用）  │
│     工具集: inspect_material, get_scene_guidance,               │
│     write_storyboard, finish_plan, build_project,               │
│     synthesize_narration, run_check, update_storyboard,         │
│     render_video, finish                                        │
└───────────────────────────────────────────────────────────────┘
          │  两阶段：策划 → 人工确认分镜 JSON → 合成渲染
          ▼
HyperFrames (HTML + GSAP compositions) ─▶ hyperframes check/lint
          │
          ▼
      output.mp4
```

核心文件：

| 文件 | 职责 |
| --- | --- |
| `agent-app/harness.py` | `ToolRegistry`、两阶段工具调用循环、外部 CLI 适配器检测与调用 |
| `agent-app/pipeline.py` | 素材探测、分镜缩略图、项目生成、TTS、check 迭代、render 与产物探测 |
| `agent-app/bailian.py` | 阿里云百炼 `qwen-plus` 工具循环与 `cosyvoice-v3-flash` 配音 |
| `agent-app/scene_templates.py` | 四类场景的分镜/视觉模板 |
| `agent-app/server.py` | Web UI 与 `/api/config`、`/api/generate`、`/api/status/<id>`、`/api/confirm/<id>`、`/video/<id>` |
| `city-not-city/` | 完整 HyperFrames 示例工程（含 6 个 composition、中文旁白、脚本/规格/分镜文档） |
| `outputs/` | 两条渲染完成的 MP4 成品 |

---

## 快速开始

### 1. 前置依赖

- Python 3.10+
- Node.js 20+（`npx` 可用）
- FFmpeg / FFprobe（可来自系统 PATH，也可安装 `@ffmpeg-installer/ffmpeg` 与 `@ffprobe-installer/ffprobe`，或设置 `HYPERFRAMES_FFMPEG_PATH` / `HYPERFRAMES_FFPROBE_PATH`）
- Chrome / Edge（或设置 `HYPERFRAMES_BROWSER_PATH`）
- 中文 Noto Sans SC 字体（仓库 `city-not-city/assets/fonts/` 已附带）

```bash
pip install -r requirements.txt
npx -y hyperframes@0.10.77 --version
```

> HyperFrames 6 个核心 skills 的安装与国内网络注意事项见 [`docs/HYPERFRAMES_SETUP.md`](docs/HYPERFRAMES_SETUP.md)。

### 2. 配置阿里云百炼（可选，推荐）

```bash
# Windows PowerShell
$env:DASHSCOPE_API_KEY = "sk-..."
$env:DASHSCOPE_WORKSPACE_ID = "..."

# Linux / macOS
export DASHSCOPE_API_KEY="sk-..."
export DASHSCOPE_WORKSPACE_ID="..."
```

未配置时使用 `edge-tts` 中文神经网络配音 + 本地模板分镜（需提供 `demo_storyboard.json` 作为种子）。

### 3. 启动 Web 服务

```bash
# Windows
run.bat
# Linux / macOS
bash run.sh
# 或
python -u agent-app/server.py
```

浏览器打开 <http://127.0.0.1:8765>，填写素材路径、场景类型与 harness 模式，点击「启动 Harness 生成视频」；策划完成后可在页面直接编辑分镜 JSON 再确认渲染。

### 4. 命令行直接调用 harness

```python
import sys
sys.path.insert(0, "agent-app")
import harness

result = harness.run_harness(
    material=r"D:\path\to\material.mp4",
    work_dir="jobs/demo",
    scenario="knowledge",
    harness_type="auto",          # auto / bailian / local / codex / opencode / claude / pi
)
print(result["output"])
```

### 5. 外部 CLI harness（方案一扩展）

`harness.detect_harnesses()` 会自动检测本机是否安装 `codex`、`opencode`、`claude`、`pi`。安装任一 CLI 后，在 Web UI 中选择对应模式，或调用：

```python
from harness import run_external_cli_harness
run_external_cli_harness("opencode", material, work_dir, scenario="story")
```

适配器定义见 `agent-app/harness.py` 中的 `CLI_HARNESSES`。

---

## 验收记录

详见 [`docs/ACCEPTANCE.md`](docs/ACCEPTANCE.md)，包含：

- HyperFrames 6/6 核心 skills 校验
- `hyperframes check` / `lint` 通过记录
- 百炼真实链路工具轨迹（`inspect_material → ... → render_video → finish`）
- 成品视频 ffprobe 参数
- 分镜缩略图预览 `docs/preview-contact-sheet.jpg`

---

## 安全说明

- 本仓库**不包含任何 API Key**。密钥仅通过环境变量 `DASHSCOPE_API_KEY` 读取。
- 如曾在截图或日志中暴露过百炼 Key，请及时在阿里云控制台轮换。

## License

MIT，见 [LICENSE](LICENSE)。
