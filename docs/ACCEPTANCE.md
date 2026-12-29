# 验收记录

## 1. HyperFrames 与核心 Skills

- CLI 版本：`hyperframes@0.10.77`
- 6/6 核心 skills 已就位：`hyperframes`、`hyperframes-cli`、`hyperframes-registry`、`media-use`、`reverse-any-video`、`style-sampling`
- `hyperframes check` / `lint` 通过（安全区、字号、遮挡、dead_stretch 告警已逐项修复）

## 2. 渲染成品（ffprobe 实测）

| 文件 | 时长 | 分辨率 | 帧率 | 视频 / 音频 | 大小 | 配音链路 |
| --- | --- | --- | --- | --- | --- | --- |
| `outputs/city-not-city-v2.mp4` | 41.000s | 1080×1920 | 30/1 | h264 + aac | 1,801,798 B | edge-tts `zh-CN-XiaoyiNeural` |
| `outputs/city-not-city-bailian.mp4` | 41.000s | 1080×1920 | 30/1 | h264 + aac | 1,633,710 B | 百炼 `qwen-plus` 分镜 + `cosyvoice-v3-flash` |
| `outputs/city-not-city-opencode.mp4` | 41.000s | 1080×1920 | 30/1 | h264 + aac | 1,639,610 B | opencode CLI（qwen-plus 决策）+ 内嵌 harness |

分镜缩略图预览：`docs/preview-contact-sheet.jpg`

## 3. 嵌入式 Agent Harness 工具链

HTTP 作业（百炼真实链路 `bailian=true`）工具调用轨迹：

```text
inspect_material → get_scene_guidance → write_storyboard → finish_plan
→ build_project → synthesize_narration → run_check → render_video → finish
```

覆盖场景：

| 场景 | key | 说明 |
| --- | --- | --- |
| 知识科普 | `knowledge` | 提问钩子 → 概念定义 → 要点拆解 → 误区 → 总结 |
| 微课生成 | `microcourse` | 目标 → 讲解 → 练习 → 答案 → 小结 |
| 小故事 | `story` | 铺垫 → 冲突 → 转折 → 结局 → 金句 |
| 广告宣传 | `ad` | 痛点 → 亮相 → 卖点 → 场景 → CTA |

## 4. 方案一：外部 CLI Harness 适配器

`harness.detect_harnesses()` 自动探测 `codex / opencode / claude / pi`。

Web UI 与 `harness.run_external_cli_harness(name, material, work_dir, scenario)` 均已打通；外部 CLI 负责素材判断与工具决策，调用 `agent-app/cli_harness_entry.py` 驱动确定性 HyperFrames 流水线并产出 `output.mp4`。

### 外部 CLI 实测（opencode 1.19.6）

配置 `~/.config/opencode/opencode.json` 使用百炼 OpenAI 兼容接口 `dashscope/qwen-plus`，然后执行：

```python
from harness import run_external_cli_harness
result = run_external_cli_harness("opencode", material, work_dir, scenario="knowledge")
```

实测结果：`ok=true`，产出 `output.mp4`（41.000s、1080×1920、30fps、h264+aac、1,639,610 B），opencode 汇报「分镜共 6 场，已循环处理并完成配音、质检与渲染」。

Windows 环境注意：
- 原生 `opencode.exe` 优先于 `.CMD` 包装，避免中文参数被 cmd.exe 损坏；
- 非 ASCII 素材路径自动复制为工作目录内 ASCII 别名 `material.mp4`；
- 设置 `OPENCODE_EXPERIMENTAL_BASH_DEFAULT_TIMEOUT_MS=600000` 与 `OPENCODE_GIT_BASH_PATH`；
- 渲染前清理 `~/.cache/hyperframes/locks/render.lock*` 残留锁；
- 沙箱可能拦截 `reg.exe` 收尾调用，以 `ffprobe` 产物探测为唯一成功判据。

## 5. 本地 API 冒烟

```bash
python -u agent-app/server.py
# GET  http://127.0.0.1:8765/api/config
# POST http://127.0.0.1:8765/api/generate  {"material":"...","scenario":"auto","harness":"auto"}
# GET  http://127.0.0.1:8765/api/status/<job_id>
# POST http://127.0.0.1:8765/api/confirm/<job_id>  {"storyboard":{...}}
# GET  http://127.0.0.1:8765/video/<job_id>  → video/mp4
```
