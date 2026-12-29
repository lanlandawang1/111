"""可插拔智能体 harness：把 HyperFrames 工具集交给模型自主驱动视频制作。

支持三种运行模式：
  - bailian：百炼 qwen-plus 原生 tool-calling 多轮循环（推荐，需 DASHSCOPE_API_KEY）
  - local：本地启发式工具循环（无 Key 时回退，使用场景模板或已确认分镜，仍完整走工具链）
  - codex / opencode / claude / pi：外部 CLI harness 适配器（需本机已安装对应 CLI）

工具集由 ToolRegistry 统一定义，阶段分为「分镜策划」与「合成渲染」，
两阶段之间可在 Web 应用层插入人工分镜确认/修改。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

import bailian
import pipeline
import scene_templates

ROOT = Path(__file__).resolve().parent
CLI_HARNESSES: dict[str, dict[str, Any]] = {
    "codex": {"bin": "codex", "args": ["exec", "--full-auto", "--skip-git-repo-check", "{prompt}"]},
    "opencode": {"bin": "opencode", "args": ["run", "--auto", "{prompt}"]},
    "claude": {"bin": "claude", "args": ["-p", "{prompt}", "--permission-mode", "bypassPermissions"]},
    "pi": {"bin": "pi", "args": ["--print", "{prompt}"]},
}


def _cli_binary(name: str) -> str | None:
    """定位外部 CLI 原生可执行文件；Windows 下优先绕过 .CMD/.PS1 包装以保留中文参数。"""
    hit = shutil.which(name)
    if not hit:
        return None
    path = Path(hit)
    if path.suffix.lower() in (".cmd", ".bat", ".ps1"):
        for candidate in [
            path.parent / "node_modules" / "opencode-ai" / "bin" / (name + ".exe"),
            path.parent / "node_modules" / "openai-codex" / "bin" / (name + ".exe"),
            path.parent / "node_modules" / f"@{name}" / "cli" / "bin" / (name + ".exe"),
            path.parent / (name + ".exe"),
        ]:
            if candidate.exists():
                return str(candidate)
    return hit


def detect_harnesses() -> dict[str, bool]:
    return {name: bool(_cli_binary(cfg["bin"])) for name, cfg in CLI_HARNESSES.items()}


def select_harness(requested: str = "auto") -> str:
    if requested and requested != "auto":
        return requested
    if bailian.has_key():
        return "bailian"
    installed = detect_harnesses()
    hit = next((k for k, v in installed.items() if v), None)
    return hit or "local"


class ToolRegistry:
    """把 Python 函数包装成 OpenAI function-calling 工具并记录调用轨迹。"""

    def __init__(self) -> None:
        self._tools: dict[str, dict[str, Any]] = {}

    def register(self, name: str, description: str, parameters: dict, fn: Callable) -> None:
        self._tools[name] = {
            "name": name,
            "description": description,
            "parameters": parameters,
            "fn": fn,
        }

    def schemas(self) -> list[dict]:
        return [
            {"type": "function", "function": {k: v for k, v in t.items() if k != "fn"}}
            for t in self._tools.values()
        ]

    def call(self, name: str, arguments: dict, trace: list[dict]) -> dict:
        if name not in self._tools:
            return {"ok": False, "error": f"未知工具: {name}"}
        try:
            result = self._tools[name]["fn"](**arguments)
            summary = json.dumps(result, ensure_ascii=False)
            trace.append({"tool": name, "args": arguments, "result": summary[:600]})
            return result if isinstance(result, dict) else {"ok": True, "result": result}
        except Exception as exc:  # noqa: BLE001
            err = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            trace.append({"tool": name, "args": arguments, "result": json.dumps(err, ensure_ascii=False)})
            return err


def _as_text(value: Any) -> str:
    """把模型可能输出的字符串数组/数字规范化为纯文本（数组按行拼接）。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (list, tuple)):
        return "\n".join(_as_text(v) for v in value if _as_text(v))
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return str(value).strip()


def _validate_storyboard(sb: dict, duration_hint: float) -> dict:
    """校验分镜结构并做安全区/时长规范化，不改写文案事实。"""
    if not isinstance(sb, dict) or not isinstance(sb.get("scenes"), list) or not sb["scenes"]:
        raise ValueError("分镜必须包含非空 scenes 数组")
    scenes = sb["scenes"]
    cursor = 0.0
    used_ids: set[str] = set()
    for i, sc in enumerate(scenes):
        # HyperFrames 的 CSS/GSAP 选择器使用 #<id>-xxx，id 必须以字母开头
        raw_id = str(sc.get("id") or "").strip()
        sid = raw_id if raw_id[:1].isalpha() and raw_id.replace("_", "").isalnum() else f"s{i + 1}"
        if sid in used_ids:
            sid = f"s{i + 1}"
        used_ids.add(sid)
        sc["id"] = sid
        sc["start"] = round(float(sc.get("start", cursor)), 2)
        sc["duration"] = round(float(sc.get("duration", 4.0)), 2)
        if sc["duration"] < 1.5:
            raise ValueError(f"{sc['id']} 时长过短（<1.5s）")
        cursor = sc["start"] + sc["duration"]
        for key in ("hero", "caption", "narration", "accent"):
            sc[key] = _as_text(sc.get(key, ""))
        sc.setdefault("bg", "#FFD400")
        sc.setdefault("icon", "none")
        if len(sc["hero"].replace("\n", "")) > 24:
            raise ValueError(f"{sc['id']} hero 超过 24 字，需精简")
    sb["duration"] = float(sb.get("duration") or max(duration_hint, cursor))
    return sb


class HarnessContext:
    """一次视频生成任务的共享状态与工具集。"""

    def __init__(self, material: str, work_dir: str, scenario: str, extra_prompt: str = "") -> None:
        self.material = material
        self.work = Path(work_dir)
        self.work.mkdir(parents=True, exist_ok=True)
        self.project = self.work / "project"
        self.output = self.work / "output.mp4"
        self.scenario = scenario
        self.extra_prompt = extra_prompt
        self.material_info: dict[str, Any] = {}
        self.contact_sheet = ""
        self.storyboard: dict[str, Any] = {}
        self.render_result: dict[str, Any] = {}
        self.plan_trace: list[dict] = []
        self.exec_trace: list[dict] = []
        self.on_progress: Callable[[str, str], None] = lambda stage, message: None
        self.plan_tools = self._build_plan_tools()
        self.exec_tools = self._build_exec_tools()

    def _build_plan_tools(self) -> ToolRegistry:
        reg = ToolRegistry()
        ctx = self

        def inspect_material() -> dict:
            ctx.material_info = pipeline.probe_material(ctx.material)
            ctx.contact_sheet = str(pipeline.make_contact_sheet(ctx.material, ctx.work / "contact-sheet.jpg"))
            return {"material": ctx.material_info, "contact_sheet": ctx.contact_sheet}

        def get_scene_guidance() -> dict:
            t = scene_templates.SCENES.get(ctx.scenario, scene_templates.SCENES["knowledge"])
            return {"scenario": ctx.scenario, "template": t, "extra_prompt": ctx.extra_prompt}

        def write_storyboard(storyboard: dict) -> dict:
            sb = _validate_storyboard(storyboard, ctx.material_info.get("duration", 41.0))
            ctx.storyboard = sb
            (ctx.work / "STORYBOARD.json").write_text(
                json.dumps(sb, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            return {"ok": True, "scenes": len(sb["scenes"]), "duration": sb["duration"]}

        def finish_plan() -> dict:
            return {"ok": bool(ctx.storyboard), "ready": bool(ctx.storyboard)}

        reg.register("inspect_material", "探测输入素材的分辨率/时长/音轨并生成关键帧拼图",
                     {"type": "object", "properties": {}}, inspect_material)
        reg.register("get_scene_guidance", "获取场景模板、叙事节拍与事实约束",
                     {"type": "object", "properties": {}}, get_scene_guidance)
        reg.register("write_storyboard", "提交结构化分镜 JSON（含 scenes/hero/caption/narration/bg）",
                     {"type": "object", "properties": {"storyboard": {"type": "object"}},
                      "required": ["storyboard"]}, write_storyboard)
        reg.register("finish_plan", "分镜完成后结束策划阶段",
                     {"type": "object", "properties": {}}, finish_plan)
        return reg

    def _build_exec_tools(self) -> ToolRegistry:
        reg = ToolRegistry()
        ctx = self

        def get_storyboard() -> dict:
            return ctx.storyboard

        def build_project() -> dict:
            p = pipeline.build_project(ctx.storyboard, ctx.project)
            return {"ok": True, "project": str(p), "scenes": len(ctx.storyboard["scenes"])}

        def synthesize_narration() -> dict:
            p = pipeline.build_narration(
                ctx.storyboard["scenes"], float(ctx.storyboard["duration"]), ctx.project
            )
            return {"ok": True, "narration": str(p), "duration": float(ctx.storyboard["duration"])}

        def run_check() -> dict:
            return pipeline.check_project(ctx.project)

        def update_storyboard(patch: dict) -> dict:
            """根据 check 告警微调分镜（时长/文案/背景色），不虚构新事实。"""
            scenes = patch.get("scenes") if isinstance(patch.get("scenes"), list) else None
            if scenes:
                for old, new in zip(ctx.storyboard["scenes"], scenes):
                    for k in ("hero", "accent", "caption", "narration", "bg", "duration"):
                        if k in new:
                            old[k] = new[k]
            sb = _validate_storyboard(ctx.storyboard, ctx.material_info.get("duration", 41.0))
            (ctx.work / "STORYBOARD.json").write_text(
                json.dumps(sb, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            pipeline.build_project(sb, ctx.project)
            pipeline.build_narration(sb["scenes"], float(sb["duration"]), ctx.project)
            return {"ok": True, "updated": True, "scenes": len(sb["scenes"])}

        def render_video() -> dict:
            ctx.render_result = pipeline.render_project(ctx.project, ctx.output)
            return {"ok": True, **ctx.render_result}

        def finish() -> dict:
            return {"ok": True, "output": str(ctx.output)}

        reg.register("get_storyboard", "读取当前确认的分镜",
                     {"type": "object", "properties": {}}, get_storyboard)
        reg.register("build_project", "按分镜生成 HyperFrames HTML 合成",
                     {"type": "object", "properties": {}}, build_project)
        reg.register("synthesize_narration", "生成中文配音轨并对齐分镜时间轴",
                     {"type": "object", "properties": {}}, synthesize_narration)
        reg.register("run_check", "运行 hyperframes check，返回错误与告警",
                     {"type": "object", "properties": {}}, run_check)
        reg.register("update_storyboard", "按校验结果修正分镜并重建合成",
                     {"type": "object", "properties": {"patch": {"type": "object"}},
                      "required": ["patch"]}, update_storyboard)
        reg.register("render_video", "渲染 MP4 并用 ffprobe 核验产物",
                     {"type": "object", "properties": {}}, render_video)
        reg.register("finish", "结束交付",
                     {"type": "object", "properties": {}}, finish)
        return reg


def _bailian_tool_loop(messages: list[dict], tools: ToolRegistry, trace: list[dict],
                       max_turns: int, on_progress: Callable[[str, str], None],
                       stop_tool: str) -> dict:
    """调用百炼模型，按 tool_calls 自主循环直至调用终止工具。"""
    for turn in range(max_turns):
        on_progress("agent_turn", f"模型第 {turn + 1} 轮决策…")
        msg = bailian.chat_with_tools(messages, tools.schemas())
        messages.append(msg)
        calls = msg.get("tool_calls") or []
        if not calls:
            messages.append({"role": "user", "content": f"请调用 {stop_tool} 工具提交结果，不要只输出文字。"})
            continue
        stopped = False
        for call in calls:
            fn = call["function"]
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            on_progress("tool", f"调用工具 {fn['name']}")
            result = tools.call(fn["name"], args, trace)
            messages.append({
                "role": "tool",
                "tool_call_id": call["id"],
                "content": json.dumps(result, ensure_ascii=False)[:4000],
            })
            if fn["name"] == stop_tool:
                stopped = True
        if stopped:
            return {"ok": True, "turns": turn + 1}
    raise RuntimeError(f"harness 达到最大轮次 {max_turns} 仍未完成")


def _local_plan(ctx: HarnessContext, seed: dict | None) -> dict:
    """本地回退策划：走 inspect_material + get_scene_guidance + write_storyboard 工具链。"""
    ctx.on_progress("inspect", "探测素材并生成关键帧拼图…")
    ctx.plan_tools.call("inspect_material", {}, ctx.plan_trace)
    ctx.plan_tools.call("get_scene_guidance", {}, ctx.plan_trace)
    if seed is None:
        raise RuntimeError(
            "本地 harness 无大模型的分镜创作能力：请提供已确认的分镜（storyboard_seed），"
            "或配置 DASHSCOPE_API_KEY 启用百炼 qwen-plus 自动分镜。"
        )
    sb = scene_templates.storyboard_from_seed(seed, ctx.scenario)
    ctx.on_progress("storyboard", f"按「{scene_templates.SCENES.get(ctx.scenario, {}).get('label', '自定义')}」模板规范化分镜…")
    res = ctx.plan_tools.call("write_storyboard", {"storyboard": sb}, ctx.plan_trace)
    if not res.get("ok"):
        raise RuntimeError(str(res))
    ctx.plan_tools.call("finish_plan", {}, ctx.plan_trace)
    return {"ok": True, "turns": len(ctx.plan_trace), "mode": "local-heuristic"}


def _bailian_plan(ctx: HarnessContext) -> dict:
    ctx.on_progress("inspect", "探测素材并生成关键帧拼图…")
    ctx.plan_tools.call("inspect_material", {}, ctx.plan_trace)
    guidance = ctx.plan_tools.call("get_scene_guidance", {}, ctx.plan_trace)
    system = (
        scene_templates.system_guidance(ctx.scenario, ctx.material_info.get("duration", 41.0))
        + "\n\n请按流程调用工具：先 get_scene_guidance，再 write_storyboard 提交完整分镜，"
          "最后调用 finish_plan。素材时长以 inspect_material 返回为准。"
    )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps({
            "material": ctx.material_info,
            "contact_sheet": ctx.contact_sheet,
            "scene_guidance": guidance,
            "extra_prompt": ctx.extra_prompt,
        }, ensure_ascii=False)},
    ]
    out = _bailian_tool_loop(messages, ctx.plan_tools, ctx.plan_trace, 8,
                             ctx.on_progress, "finish_plan")
    if not ctx.storyboard:
        raise RuntimeError("harness 未产出有效分镜")
    return {"ok": True, **out, "mode": "bailian"}


def plan_storyboard(material: str, work_dir: str, scenario: str = "auto",
                    harness_type: str = "auto", extra_prompt: str = "",
                    storyboard_seed: dict | None = None,
                    on_progress: Callable[[str, str], None] | None = None,
                    max_iterations: int = 3) -> dict:
    """阶段一：由 harness 自主完成素材分析与分镜策划。"""
    actual_scenario = "knowledge" if scenario == "auto" else scenario
    ctx = HarnessContext(material, work_dir, actual_scenario, extra_prompt)
    if on_progress:
        ctx.on_progress = on_progress
    mode = select_harness(harness_type)
    if mode == "bailian":
        plan = _bailian_plan(ctx)
    elif mode == "local":
        plan = _local_plan(ctx, storyboard_seed)
    else:
        raise RuntimeError(f"外部 CLI harness（{mode}）仅支持在 execute_storyboard 阶段接管渲染")
    ctx.on_progress("storyboard_ready", "分镜已生成，等待确认…")
    return {
        "ctx": ctx,
        "harness": mode,
        "scenario": actual_scenario,
        "material": ctx.material_info,
        "contact_sheet": ctx.contact_sheet,
        "storyboard": ctx.storyboard,
        "trace": ctx.plan_trace,
        "plan": plan,
        "max_iterations": max_iterations,
    }


def execute_storyboard(session: dict, on_progress: Callable[[str, str], None] | None = None) -> dict:
    """阶段二：构建合成 → 配音 → check/迭代修复 → 渲染交付。"""
    ctx: HarnessContext = session["ctx"]
    if on_progress:
        ctx.on_progress = on_progress
    mode: str = session["harness"]
    max_iterations = int(session.get("max_iterations", 3))
    ctx.on_progress("build", "生成 HyperFrames 合成与配音…")
    built = ctx.exec_tools.call("build_project", {}, ctx.exec_trace)
    if not built.get("ok"):
        raise RuntimeError(f"生成 HyperFrames 合成失败：{built.get('error')}")
    narr = ctx.exec_tools.call("synthesize_narration", {}, ctx.exec_trace)
    if not narr.get("ok"):
        raise RuntimeError(f"合成配音失败：{narr.get('error')}")

    check = ctx.exec_tools.call("run_check", {}, ctx.exec_trace)
    if not check.get("ok"):
        raise RuntimeError(f"HyperFrames check 失败：{json.dumps(check.get('findings', [])[:8], ensure_ascii=False)}")

    # 校验驱动的迭代：有告警时尝试通过工具循环修正并重检
    iterations = 0
    if check.get("warningCount", 0) > 0:
        if mode == "bailian":
            messages = [
                {"role": "system", "content": scene_templates.system_guidance(
                    ctx.scenario, ctx.material_info.get("duration", 41.0))},
                {"role": "user", "content": json.dumps({
                    "storyboard": ctx.storyboard,
                    "check_findings": check["findings"],
                    "instruction": "根据 check 告警调用 update_storyboard 修正，再调用 run_check 复检，最后调用 finish。",
                }, ensure_ascii=False)},
            ]
            try:
                _bailian_tool_loop(messages, ctx.exec_tools, ctx.exec_trace, 3,
                                   ctx.on_progress, "finish")
                iterations += 1
                check = ctx.exec_tools.call("run_check", {}, ctx.exec_trace)
            except RuntimeError as exc:
                # 告警属非阻断项：模型迭代未收敛时保留当前有效分镜继续交付
                ctx.on_progress("build", f"分镜迭代未收敛，保留当前版本继续渲染：{exc}")
                check = ctx.exec_tools.call("run_check", {}, ctx.exec_trace)
                if not check.get("ok"):
                    raise
        else:
            # 本地回退：dead_stretch 等非阻断告警记录后继续渲染
            iterations += 1

    ctx.on_progress("render", "调用 hyperframes 渲染成品 MP4…")
    render = ctx.exec_tools.call("render_video", {}, ctx.exec_trace)
    ctx.exec_tools.call("finish", {}, ctx.exec_trace)
    if not render.get("ok"):
        raise RuntimeError(f"渲染失败：{render}")
    result = {
        "output": render["output"],
        "duration": render["duration"],
        "width": render["width"],
        "height": render["height"],
        "size_bytes": render["size_bytes"],
        "check_ok": check["ok"],
        "warnings": check["warningCount"],
        "iterations": iterations,
        "harness": mode,
        "scenario": session["scenario"],
        "material": ctx.material_info,
        "storyboard": ctx.storyboard,
        "trace": ctx.plan_trace + ctx.exec_trace,
    }
    ctx.on_progress("done", "视频已生成")
    return result


def run_external_cli_harness(name: str, material: str, work_dir: str,
                             scenario: str, extra_prompt: str = "") -> dict:
    """在外部 CLI harness（codex/opencode/claude/pi）中驱动 HyperFrames 完成制作。"""
    cfg = CLI_HARNESSES.get(name)
    if not cfg:
        raise ValueError(f"不支持的外部 harness: {name}")
    binary = _cli_binary(cfg["bin"])
    if not binary:
        raise RuntimeError(f"未检测到 {cfg['bin']}，请先安装 {name} CLI 或改用 bailian / local 模式")
    material_abs = str(Path(material).resolve())
    work_abs = str(Path(work_dir).resolve())
    Path(work_abs).mkdir(parents=True, exist_ok=True)
    # 外部 CLI 的 shell 工具在 Windows 控制台可能按 GBK 解析命令行，
    # 非 ASCII 素材路径统一复制为工作目录下的 ASCII 别名，避免编码损坏。
    if not material_abs.isascii():
        import shutil as _shutil
        alias = Path(work_abs) / "material.mp4"
        if not alias.exists() or alias.stat().st_size != Path(material_abs).stat().st_size:
            _shutil.copy2(material_abs, alias)
        material_abs = str(alias)
    entry = (ROOT / "cli_harness_entry.py").resolve()
    python_exe = sys.executable
    try:
        probe_hint = json.dumps(pipeline.probe_material(material_abs), ensure_ascii=False)
    except Exception:  # noqa: BLE001
        probe_hint = "（素材探测失败，请按指定场景执行）"
    prompt = (
        "你是视频制作总监。请用 shell 工具执行下面这一条命令并等待它完成，不要修改代码、不要安装依赖：\n"
        f'"{python_exe}" "{entry}" --material "{material_abs}" --work-dir "{work_abs}" --scenario <场景>\n'
        "其中 <场景> 从 knowledge（知识科普）/ microcourse（微课生成）/ story（小故事）/ ad（广告宣传）中选择一个。\n"
        f"素材探测结果：{probe_hint}\n"
        f"指定场景：{scenario}（auto 表示由你根据素材判断）。"
        f"补充要求：{extra_prompt or '忠于素材事实，不虚构'}。\n"
        f"该命令会驱动嵌入式 tool-calling harness 与 HyperFrames 完成分镜、配音、check 和渲染，"
        f"在 {work_abs}\\output.mp4 生成成品。命令结束后简要汇报结果。"
    )
    cmd = [binary, *[a.replace("{prompt}", prompt) for a in cfg["args"]]]
    cli_env = os.environ.copy()
    cli_env["OPENCODE_EXPERIMENTAL_BASH_DEFAULT_TIMEOUT_MS"] = "600000"
    if not cli_env.get("OPENCODE_GIT_BASH_PATH"):
        git_bash = shutil.which("bash")
        if git_bash:
            cli_env["OPENCODE_GIT_BASH_PATH"] = git_bash
    proc = subprocess.run(cmd, cwd=str(ROOT.parent), capture_output=True, text=True,
                          timeout=1800, env=cli_env)
    output = Path(work_abs) / "output.mp4"
    if not output.exists():
        raise RuntimeError(f"{name} 未产出 output.mp4：{(proc.stderr or proc.stdout)[-1500:]}")
    probe = pipeline.probe_material(output)
    return {"ok": True, "harness": name, "output": str(output), "material": probe,
            "stdout_tail": proc.stdout[-1500:]}


def run_harness(material: str, work_dir: str, scenario: str = "auto",
                harness_type: str = "auto", extra_prompt: str = "",
                storyboard_seed: dict | None = None,
                on_progress: Callable[[str, str], None] | None = None,
                max_iterations: int = 3) -> dict:
    """一键执行两阶段 harness（不经人工确认）。"""
    session = plan_storyboard(material, work_dir, scenario, harness_type, extra_prompt,
                              storyboard_seed, on_progress, max_iterations)
    return execute_storyboard(session, on_progress)
