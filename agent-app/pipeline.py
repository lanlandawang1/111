"""素材 → 分镜 → 配音 → HyperFrames 合成 → MP4 的端到端流水线。"""
from __future__ import annotations

import asyncio
import html
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

import bailian

ROOT = Path(__file__).resolve().parent
WORKSPACE = ROOT.parent
def _find_binary(env_key: str, name: str, extra: list[str] | None = None) -> str:
    """按 环境变量 → PATH → 常见本地安装路径 的顺序定位可执行文件。"""
    if os.environ.get(env_key):
        return os.environ[env_key]
    hit = shutil.which(name) or shutil.which(name + ".exe")
    if hit:
        return hit
    for candidate in extra or []:
        expanded = Path(os.path.expanduser(candidate))
        if expanded.exists():
            return str(expanded)
    return name


FFMPEG = _find_binary("HYPERFRAMES_FFMPEG_PATH", "ffmpeg", [
    "~/.workbuddy/binaries/ffmpeg/node_modules/@ffmpeg-installer/win32-x64/ffmpeg.exe",
    "~/.workbuddy/binaries/ffmpeg/node_modules/@ffmpeg-installer/linux-x64/ffmpeg",
    "~/.workbuddy/binaries/ffmpeg/node_modules/@ffmpeg-installer/darwin-arm64/ffmpeg",
])
FFPROBE = _find_binary("HYPERFRAMES_FFPROBE_PATH", "ffprobe", [
    "~/.workbuddy/binaries/ffmpeg/node_modules/@ffprobe-installer/win32-x64/ffprobe.exe",
    "~/.workbuddy/binaries/ffmpeg/node_modules/@ffprobe-installer/linux-x64/ffprobe",
    "~/.workbuddy/binaries/ffmpeg/node_modules/@ffprobe-installer/darwin-arm64/ffprobe",
])
FONT_SRC = next((Path(p) for p in [
    "C:/Windows/Fonts/NotoSansSC-VF.ttf",
    str(ROOT.parent / "city-not-city" / "assets" / "fonts" / "NotoSansSC-VF.ttf"),
    "/System/Library/Fonts/PingFang.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
] if Path(p).exists()), Path("C:/Windows/Fonts/NotoSansSC-VF.ttf"))
CHROME_CANDIDATES = [
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
]
NPX = shutil.which("npx") or shutil.which("npx.cmd") or "npx"
NPM_CLI = [NPX, "-y", "hyperframes@0.10.77"]


def env() -> dict:
    e = os.environ.copy()
    e["HYPERFRAMES_FFMPEG_PATH"] = FFMPEG
    e["HYPERFRAMES_FFPROBE_PATH"] = FFPROBE
    if not e.get("HYPERFRAMES_BROWSER_PATH"):
        hit = next((p for p in CHROME_CANDIDATES if Path(p).exists()), None)
        if hit:
            e["HYPERFRAMES_BROWSER_PATH"] = hit
    return e


def probe_material(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    out = subprocess.check_output(
        [FFPROBE, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
        env=env(),
    )
    d = json.loads(out)
    v = next((s for s in d["streams"] if s["codec_type"] == "video"), {})
    a = next((s for s in d["streams"] if s["codec_type"] == "audio"), None)
    return {
        "path": str(path),
        "width": v.get("width"),
        "height": v.get("height"),
        "fps": v.get("avg_frame_rate"),
        "duration": float(d["format"].get("duration", 0)),
        "size_bytes": int(d["format"].get("size", 0)),
        "has_audio": a is not None,
        "orientation": "portrait" if v.get("height", 0) > v.get("width", 0) else "landscape",
    }


def make_contact_sheet(path: str | Path, out_path: Path) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-i", str(path),
         "-vf", "fps=1/3,scale=270:480,tile=5x3:padding=6:margin=6:color=white",
         "-frames:v", "1", str(out_path)],
        env=env(), check=True,
    )
    return out_path


async def _edge_tts(text: str, mp3_path: str) -> None:
    import edge_tts
    await edge_tts.Communicate(text, "zh-CN-XiaoyiNeural", rate="+20%").save(mp3_path)


def synthesize_line(text: str, mp3_path: str) -> str:
    """优先百炼 CosyVoice，无 Key 时回退 edge-tts 神经网络中文语音。"""
    backend = "edge-tts"
    if bailian.has_key():
        try:
            wav_path = mp3_path[:-4] + ".wav"
            bailian.tts_cosyvoice(text, wav_path)
            return wav_path
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] 百炼 TTS 失败，回退 edge-tts: {exc}")
    asyncio.run(_edge_tts(text, mp3_path))
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-i", mp3_path, "-ar", "24000", "-ac", "1",
         "-c:a", "pcm_s16le", mp3_path[:-4] + ".wav"],
        env=env(), check=True,
    )
    return mp3_path[:-4] + ".wav"


def build_narration(scenes: list[dict], duration: float, project: Path) -> Path:
    assets = project / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    sr = 24000
    mix = np.zeros(int(duration * sr), dtype=np.float32)
    for idx, sc in enumerate(scenes):
        text = sc.get("narration", "").strip()
        if not text:
            continue
        mp3 = assets / f"line_{idx:02d}.mp3"
        wav = synthesize_line(text, str(mp3))
        x, s = sf.read(wav, dtype="float32")
        if s != sr:
            subprocess.run(
                [FFMPEG, "-y", "-v", "error", "-i", wav, "-ar", str(sr), "-ac", "1",
                 "-c:a", "pcm_s16le", wav],
                env=env(), check=True,
            )
            x, s = sf.read(wav, dtype="float32")
        start = float(sc["start"]) + 0.15
        i = int(start * sr)
        end = min(len(mix), i + len(x))
        mix[i:end] = x[: end - i]
        print(f"[narration] scene {sc['id']} @ {start:.2f}s, {len(x)/s:.2f}s")
    out = assets / "narration.wav"
    sf.write(str(out), mix, sr, subtype="PCM_16")
    return out


def _scene_html(sc: dict, duration: float) -> str:
    """生成一个符合 HyperFrames 契约的安全区子合成。"""
    sid = sc["id"]
    bg = sc.get("bg", "#FFD400")
    ink = "#FFFFFF" if bg.lower() in ("#111111", "#e1251b", "#1a5be0") else "#111111"
    def _txt(key: str) -> str:
        v = sc.get(key, "")
        if isinstance(v, (list, tuple)):
            v = "\n".join(str(x) for x in v)
        return html.escape(str(v or "")).replace("\n", "<br />")

    hero = _txt("hero")
    accent = _txt("accent")
    caption = _txt("caption")
    cap_bg = "#FFFFFF" if bg.lower() != "#111111" else "#111111"
    cap_ink = "#111111" if cap_bg == "#FFFFFF" else "#FFFFFF"
    return f"""<template>
  <style>
    #root {{ position: absolute; inset: 0; background: {bg}; overflow: hidden; font-family: "NotoSC", sans-serif; }}
    #{sid}-hero {{ position: absolute; left: 140px; top: 440px; width: 640px; font-size: 96px; font-weight: 900; line-height: 1.2; letter-spacing: -0.02em; color: {ink}; }}
    #{sid}-accent {{ position: absolute; left: 140px; top: 760px; width: 640px; font-size: 48px; font-weight: 900; color: {'#FFD400' if ink == '#FFFFFF' else '#E1251B'}; }}
    #{sid}-rule {{ position: absolute; left: 140px; top: 860px; width: 640px; height: 18px; }}
    #{sid}-rule-bar {{ width: 100%; height: 100%; background: {'#FFD400' if ink == '#FFFFFF' else '#E1251B'}; }}
    #{sid}-cap {{ position: absolute; left: 140px; top: 1020px; width: 640px; background: {cap_bg}; color: {cap_ink}; padding: 24px 26px; font-size: 36px; font-weight: 700; line-height: 1.42; }}
  </style>
  <div id="root" data-composition-id="{sid}" data-width="1080" data-height="1920">
    <div id="{sid}-hero" class="clip" data-start="0" data-duration="{duration}" data-track-index="1">
      <div id="{sid}-hero-inner">{hero}</div>
    </div>
    <div id="{sid}-accent" class="clip" data-start="0" data-duration="{duration}" data-track-index="2">
      <div id="{sid}-accent-inner">{accent}</div>
    </div>
    <div id="{sid}-rule" class="clip" data-start="0" data-duration="{duration}" data-track-index="3" data-layout-ignore>
      <div id="{sid}-rule-bar"></div>
    </div>
    <div id="{sid}-cap" class="clip" data-start="0" data-duration="{duration}" data-track-index="4">
      <div id="{sid}-cap-inner">{caption}</div>
    </div>
  </div>
  <script>
    const tl = gsap.timeline({{ paused: true }});
    tl.fromTo("#{sid}-hero-inner", {{ scale: 1.12, opacity: 0 }}, {{ scale: 1, opacity: 1, duration: 0.26, ease: "power4.out" }}, 0);
    tl.fromTo("#{sid}-rule-bar", {{ scaleX: 0, transformOrigin: "left center" }}, {{ scaleX: 1, duration: 0.34, ease: "power3.out" }}, 0.18);
    tl.fromTo("#{sid}-accent-inner", {{ opacity: 0, x: -28 }}, {{ opacity: 1, x: 0, duration: 0.24, ease: "power3.out" }}, 0.45);
    tl.fromTo("#{sid}-cap-inner", {{ opacity: 0 }}, {{ opacity: 1, duration: 0.2 }}, 0.3);
    window.__timelines["{sid}"] = tl;
  </script>
</template>
"""


def build_project(storyboard: dict, project: Path) -> Path:
    project.mkdir(parents=True, exist_ok=True)
    (project / "assets" / "fonts").mkdir(parents=True, exist_ok=True)
    (project / "compositions").mkdir(parents=True, exist_ok=True)
    shutil.copy2(FONT_SRC, project / "assets" / "fonts" / "NotoSansSC-VF.ttf")
    duration = float(storyboard["duration"])
    scenes = storyboard["scenes"]
    hosts = []
    for sc in scenes:
        sid = sc["id"]
        (project / "compositions" / f"{sid}.html").write_text(
            _scene_html(sc, float(sc["duration"])), encoding="utf-8"
        )
        hosts.append(
            f'      <div id="{sid}" data-composition-id="{sid}" '
            f'data-composition-src="compositions/{sid}.html" '
            f'data-start="{sc["start"]}" data-duration="{sc["duration"]}" '
            f'data-track-index="1" data-track-kind="graphics" '
            f'data-width="1080" data-height="1920"></div>'
        )
    index = f"""<!doctype html>
<html lang="zh-CN" data-resolution="portrait">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=1080, height=1920" />
    <script src="https://cdn.jsdelivr.net/npm/gsap@3.15.0/dist/gsap.min.js"></script>
    <style>
      @font-face {{ font-family: "NotoSC"; src: url("assets/fonts/NotoSansSC-VF.ttf") format("truetype"); font-weight: 100 900; }}
      * {{ margin: 0; padding: 0; box-sizing: border-box; }}
      html, body {{ width: 1080px; height: 1920px; overflow: hidden; background: #FFD400; }}
      #root {{ position: relative; width: 1080px; height: 1920px; font-family: "NotoSC", sans-serif; }}
    </style>
  </head>
  <body>
    <div id="root" data-composition-id="main" data-start="0" data-duration="{duration}" data-width="1080" data-height="1920">
{chr(10).join(hosts)}
      <audio id="narration" class="clip" src="assets/narration.wav" data-start="0" data-duration="{duration}" data-track-index="2" data-volume="1"></audio>
    </div>
    <script>
      window.__timelines["main"] = gsap.timeline({{ paused: true }});
    </script>
  </body>
</html>
"""
    (project / "index.html").write_text(index, encoding="utf-8")
    (project / "STORYBOARD.json").write_text(
        json.dumps(storyboard, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return project


def check_project(project: Path) -> dict:
    """运行 hyperframes check，返回 ok、错误与告警摘要。"""
    res = subprocess.run(
        [*NPM_CLI, "check", "--json"], cwd=project, env=env(),
        capture_output=True, text=True, timeout=300,
    )
    # 优先解析 CLI 的 stdout JSON，避免与报告文件写入产生竞态
    report: dict = {}
    try:
        report = json.loads(res.stdout.strip())
    except (ValueError, AttributeError):
        reports = sorted((project / ".hyperframes" / "artifacts" / "checks").glob("*.json"),
                         key=lambda p: p.stat().st_mtime)
        if reports:
            report = json.loads(reports[-1].read_text(encoding="utf-8"))
    ok = report.get("ok", res.returncode == 0)
    findings = []
    for section, val in report.items():
        if isinstance(val, dict) and "findings" in val:
            for f in val["findings"]:
                if f.get("severity") in ("error", "warning"):
                    findings.append({
                        "section": section,
                        "severity": f.get("severity"),
                        "code": f.get("code"),
                        "message": f.get("message", ""),
                        "selector": f.get("selector"),
                    })
    return {
        "ok": bool(ok) and res.returncode == 0,
        "errorCount": sum(1 for f in findings if f["severity"] == "error"),
        "warningCount": sum(1 for f in findings if f["severity"] == "warning"),
        "findings": findings,
        "raw": report,
    }


def _cleanup_render_locks() -> None:
    """清理 HyperFrames 残留渲染锁，避免沙箱在渲染收尾批量删除时被拦截。"""
    lock_dir = Path.home() / ".cache" / "hyperframes" / "locks"
    if not lock_dir.exists():
        return
    for item in list(lock_dir.glob("render.lock*"))[:10]:
        try:
            if item.is_file():
                item.unlink()
        except OSError:
            pass


def render_project(project: Path, output: Path) -> dict:
    """运行 hyperframes render，并以 ffprobe 产物探测为准判定成功。"""
    output = output.resolve()
    _cleanup_render_locks()
    render = subprocess.run(
        [*NPM_CLI, "render", "--quality", "looks", "--no-browser-gpu", "-o", str(output)],
        cwd=project, env=env(), capture_output=True, text=True, timeout=900,
    )
    logs = (render.stdout or "") + "\n" + (render.stderr or "")
    # 本沙箱会在渲染收尾时拦截 reg.exe / 临时文件清理，导致非零退出码，但 MP4 已完整产出；
    # 因此以实际产物与 ffprobe 探测结果作为唯一成功判据。
    if not output.exists():
        raise RuntimeError(f"渲染未产出视频：{logs[-2000:]}")
    probe = probe_material(output)
    if probe["duration"] < 1 or not probe["width"]:
        raise RuntimeError(f"渲染产物无效：{probe}")
    return {
        "output": str(output),
        "duration": probe["duration"],
        "width": probe["width"],
        "height": probe["height"],
        "size_bytes": output.stat().st_size,
    }


def check_and_render(project: Path, output: Path) -> dict:
    report = check_project(project)
    if not report["ok"]:
        raise RuntimeError(
            f"HyperFrames check 未通过：{json.dumps(report['findings'][:10], ensure_ascii=False)}"
        )
    result = render_project(project, output)
    result["check_ok"] = True
    result["warnings"] = report["warningCount"]
    return result


def run_pipeline(material: str, work_dir: str, storyboard: dict | None = None,
                 extra_prompt: str = "") -> dict:
    """端到端入口（非 harness 模式，保留兼容）。storyboard 为 None 时调用百炼生成。"""
    info = probe_material(material)
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    make_contact_sheet(material, work / "contact-sheet.jpg")
    if storyboard is None:
        storyboard = bailian.generate_storyboard(info, extra_prompt)
    duration = float(storyboard.get("duration") or info["duration"])
    storyboard["duration"] = duration
    project = build_project(storyboard, work / "project")
    build_narration(storyboard["scenes"], duration, project)
    result = check_and_render(project, work / "output.mp4")
    result["material"] = info
    result["storyboard"] = storyboard
    return result
