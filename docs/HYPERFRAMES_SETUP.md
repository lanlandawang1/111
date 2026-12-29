# HyperFrames 安装与 6 个核心 Skills

本项目使用 HyperFrames `0.10.77` 渲染。npm 包默认只带 3 个 skills，其余 3 个需从官方仓库补齐；否则 `hyperframes` 会报缺失核心 skill 的警告。

## 安装

```bash
npx -y hyperframes@0.10.77 --version
```

目标 skills 目录（与运行时一致）：`~/.workbuddy/skills/`（或 HyperFrames 提示的 skills 路径）。需确保以下 6 个目录均存在 `SKILL.md`：

| Skill | 用途 |
| --- | --- |
| `hyperframes` | 渲染契约与工作循环（先读） |
| `hyperframes-cli` | CLI：init / check / lint / snapshot / render |
| `hyperframes-registry` | 可编辑的现成组件与 block |
| `media-use` | 媒体（配音、音乐、音效、转写） |
| `reverse-any-video` | 反推已有视频为可编辑工程（Pro） |
| `style-sampling` | 按已验证风格制作新一集（Pro） |

可从 `https://github.com/heygen-com/hyperframes/tree/v0.10.77/skills` 或 jsDelivr CDN 获取缺失的 `SKILL.md`：

```text
https://cdn.jsdelivr.net/gh/heygen-com/hyperframes@v0.10.77/skills/<name>/SKILL.md
```

## 国内环境与 Windows 常见坑

1. **浏览器卡在 `Checking browser...`**：显式设置 `HYPERFRAMES_BROWSER_PATH` 指向本机 `chrome.exe`；若存在残留 `.chrome.install.lock` 先删除。
2. **FFmpeg / FFprobe**：设置 `HYPERFRAMES_FFMPEG_PATH` 与 `HYPERFRAMES_FFPROBE_PATH`，或使用 npm 版 `@ffmpeg-installer/ffmpeg`、`@ffprobe-installer/ffprobe`。
3. **渲染收尾被安全软件拦截**：Windows 沙箱可能拦截 `reg.exe` 导致 CLI 返回非零。本项目 `pipeline.render_project` 以 `ffprobe` 实际探测产物为唯一成功判据，并在渲染前清理 `render.lock`。
4. **check 报告读取竞态**：优先解析 `hyperframes check` 的 stdout JSON。
5. **Kokoro TTS 模型下载慢**：改用 `edge-tts`（默认）或阿里云百炼 `cosyvoice-v3-flash`。

## 渲染命令

```bash
cd city-not-city
npx -y hyperframes@0.10.77 check . --quality looks --no-browser-gpu
npx -y hyperframes@0.10.77 render . --quality looks --no-browser-gpu -o output.mp4
```
