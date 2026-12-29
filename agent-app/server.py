"""视频制作智能体 Web 服务：嵌入可插拔 agent harness，输入素材自动输出视频。

支持百炼 qwen-plus 工具循环、四类场景模板、人工分镜确认与迭代。
"""
from __future__ import annotations

import json
import os
import threading
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import bailian
import harness
import scene_templates

ROOT = Path(__file__).resolve().parent
JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()

UI = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>视频制作智能体 · Agent Harness</title>
<style>
  *{box-sizing:border-box} body{margin:0;background:#f5f5f3;color:#111;font-family:"Microsoft YaHei",sans-serif}
  .wrap{max-width:920px;margin:32px auto;padding:0 20px}
  h1{font-size:26px;margin:0 0 6px} .sub{color:#666;margin:0 0 20px;font-size:13px}
  .card{background:#fff;border:1px solid #e5e5e0;border-radius:12px;padding:22px;margin-bottom:16px}
  label{display:block;font-weight:700;margin:14px 0 6px;font-size:13px}
  input[type=text],textarea,select{width:100%;padding:10px 12px;border:1px solid #ccc;border-radius:8px;font-size:14px}
  textarea{font-family:Consolas,Monaco,monospace;font-size:12px}
  .row{display:flex;gap:12px} .row>div{flex:1}
  button{margin-top:16px;background:#111;color:#FFD400;border:0;border-radius:8px;padding:11px 22px;font-size:15px;font-weight:700;cursor:pointer}
  button:disabled{opacity:.5;cursor:not-allowed}
  .badge{display:inline-block;padding:4px 10px;border-radius:20px;font-size:12px;background:#eee;margin-right:6px}
  .badge.on{background:#e8f7ee;color:#176b3a} .badge.off{background:#fff4e5;color:#9a5b00}
  pre{background:#111;color:#f2f2f2;padding:12px;border-radius:8px;overflow:auto;font-size:12px;max-height:220px}
  video{width:100%;max-height:560px;margin-top:14px;border-radius:10px;background:#000}
  .err{color:#c00;white-space:pre-wrap} .muted{color:#777;font-size:12px}
  #confirmBox{display:none;border-top:1px solid #eee;margin-top:18px;padding-top:14px}
</style></head><body><div class="wrap">
<h1>视频制作智能体 · Agent Harness</h1>
<p class="sub">知识科普 / 微课生成 / 小故事 / 广告宣传 · HyperFrames 工具循环 · 阿里云百炼 qwen-plus + CosyVoice</p>
<div class="card">
  <div id="badges"></div>
  <label>输入素材路径（本地 mp4 / mov / webm）</label>
  <input id="material" type="text" placeholder="D:\\桌面\\594769973.mp4" />
  <div class="row">
    <div><label>视频场景</label><select id="scenario">
      <option value="auto">自动判断</option><option value="knowledge">知识科普</option>
      <option value="microcourse">微课生成</option><option value="story">小故事</option>
      <option value="ad">广告宣传</option>
    </select></div>
    <div><label>Harness 模式</label><select id="harness">
      <option value="auto">自动选择（推荐）</option><option value="bailian">百炼 tool-calling</option>
      <option value="local">本地模板循环</option><option value="codex">Codex CLI</option>
      <option value="opencode">OpenCode CLI</option><option value="claude">Claude Code CLI</option>
      <option value="pi">pi runtime</option>
    </select></div>
    <div><label>分镜迭代上限</label><select id="iterations">
      <option value="2">2 轮</option><option value="3" selected>3 轮</option><option value="5">5 轮</option>
    </select></div>
  </div>
  <label>补充要求（可选）</label>
  <textarea id="prompt" rows="2" placeholder="例如：保留原片文案，节奏更紧凑；或粘贴素材原文供本地模板使用"></textarea>
  <label>已有分镜 JSON（本地模板模式必需；百炼模式可留空）</label>
  <textarea id="seed" rows="2" placeholder='{"title":"...","duration":41,"scenes":[...]}'></textarea>
  <button id="go">启动 Harness 生成视频</button>
  <div id="status" style="margin-top:14px"></div>
  <div id="confirmBox">
    <label>分镜确认 / 迭代（可直接编辑 JSON 后提交）</label>
    <textarea id="storyboard" rows="12"></textarea>
    <button id="confirm">确认分镜并继续渲染</button>
  </div>
  <div id="result"></div>
</div></div>
<script>
const badges=document.getElementById('badges');
fetch('/api/config').then(r=>r.json()).then(d=>{
  badges.innerHTML='<span class="badge '+(d.bailian?'on':'off')+'">'+(d.bailian?'百炼 API 已配置':'百炼未配置（本地回退）')+'</span>'+
    '<span class="badge">当前 harness: '+d.selected_harness+'</span>'+
    '<span class="badge">外部 CLI: '+Object.entries(d.cli_harnesses).filter(([_,v])=>v).map(([k])=>k).join(',')+'</span>'+
    (d.missing_core_skills&&d.missing_core_skills.length?'<span class="badge off">缺失 skills: '+d.missing_core_skills.join(',')+'</span>':'');
});
let currentJob=null;
document.getElementById('go').onclick=async()=>{
  const material=document.getElementById('material').value.trim();
  const btn=document.getElementById('go'); const st=document.getElementById('status');
  if(!material){st.textContent='请先填写素材路径';return}
  btn.disabled=true; st.className=''; document.getElementById('result').innerHTML='';
  document.getElementById('confirmBox').style.display='none';
  const seedText=document.getElementById('seed').value.trim();
  let seed=null;
  if(seedText){try{seed=JSON.parse(seedText)}catch(e){st.className='err';st.textContent='分镜种子 JSON 解析失败：'+e.message;btn.disabled=false;return}}
  const body={material,extra_prompt:document.getElementById('prompt').value.trim(),
    scenario:document.getElementById('scenario').value,
    harness:document.getElementById('harness').value,
    storyboard_seed:seed,
    max_iterations:parseInt(document.getElementById('iterations').value,10)};
  const r=await fetch('/api/generate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const j=await r.json();
  if(!r.ok){st.className='err';st.textContent=j.error||'失败';btn.disabled=false;return}
  currentJob=j.job_id; st.textContent='任务 '+j.job_id+' 已启动…'; poll();
};
function poll(){
  const st=document.getElementById('status');
  const timer=setInterval(async()=>{
    const s=await (await fetch('/api/status/'+currentJob)).json();
    if(s.stage&&s.message) st.textContent='['+s.stage+'] '+s.message;
    if(s.status==='awaiting_confirmation'){
      clearInterval(timer);
      document.getElementById('storyboard').value=JSON.stringify(s.storyboard,null,2);
      document.getElementById('confirmBox').style.display='block';
      return;
    }
    if(s.status==='done'){
      clearInterval(timer);
      document.getElementById('go').disabled=false;
      document.getElementById('confirmBox').style.display='none';
      const r=s.result||{};
      document.getElementById('result').innerHTML='<video controls src="/video/'+currentJob+'"></video>'+
        '<pre>'+JSON.stringify({harness:r.harness,scenario:r.scenario,duration:r.duration,width:r.width,height:r.height,check_ok:r.check_ok,warnings:r.warnings,iterations:r.iterations,trace:(r.trace||[]).map(t=>t.tool)},null,2)+'</pre>';
    }else if(s.status==='error'){
      clearInterval(timer); document.getElementById('go').disabled=false;
      st.className='err'; st.textContent=s.error||'失败';
    }
  },1500);
}
document.getElementById('confirm').onclick=async()=>{
  const st=document.getElementById('status');
  let sb;
  try{sb=JSON.parse(document.getElementById('storyboard').value)}catch(e){st.className='err';st.textContent='分镜 JSON 解析失败：'+e.message;return}
  st.className=''; st.textContent='已确认分镜，正在构建与渲染…';
  document.getElementById('confirmBox').style.display='none';
  const r=await fetch('/api/confirm/'+currentJob,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({storyboard:sb})});
  const j=await r.json();
  if(!r.ok){st.className='err';st.textContent=j.error||'确认失败';return}
  poll();
};
</script></body></html>"""


def _progress(job_id: str, stage: str, message: str) -> None:
    with JOBS_LOCK:
        if job_id in JOBS:
            JOBS[job_id].update(stage=stage, message=message)


def _plan_worker(job_id: str, body: dict) -> None:
    try:
        def on_progress(stage: str, message: str) -> None:
            _progress(job_id, stage, message)

        requested = body.get("harness", "auto")
        if requested in harness.CLI_HARNESSES:
            work_dir = ROOT / "jobs" / job_id
            work_dir.mkdir(parents=True, exist_ok=True)
            _progress(job_id, "external_cli", f"启动外部 CLI harness：{requested}")
            result = harness.run_external_cli_harness(
                requested, body["material"], str(work_dir),
                body.get("scenario", "auto"), body.get("extra_prompt", ""),
            )
            with JOBS_LOCK:
                JOBS[job_id].update(status="done", stage="done",
                                    message=f"{requested} 已生成视频", result=result)
            return

        session = harness.plan_storyboard(
            body["material"],
            str(ROOT / "jobs" / job_id),
            scenario=body.get("scenario", "auto"),
            harness_type=body.get("harness", "auto"),
            extra_prompt=body.get("extra_prompt", ""),
            storyboard_seed=body.get("storyboard_seed"),
            on_progress=on_progress,
            max_iterations=int(body.get("max_iterations", 3)),
        )
        with JOBS_LOCK:
            JOBS[job_id]["session"] = session
        if body.get("await_confirmation", True):
            with JOBS_LOCK:
                JOBS[job_id].update(
                    status="awaiting_confirmation", stage="storyboard",
                    message="分镜已生成，请确认或修改后继续",
                    storyboard=session["storyboard"],
                    contact_sheet=session["contact_sheet"],
                    material=session["material"],
                    harness=session["harness"],
                    scenario=session["scenario"],
                )
        else:
            _execute_worker(job_id, session)
    except Exception as exc:  # noqa: BLE001
        with JOBS_LOCK:
            JOBS[job_id].update(status="error", stage="error",
                                error=f"{exc}\n{traceback.format_exc()[-800:]}")


def _execute_worker(job_id: str, session: dict) -> None:
    try:
        def on_progress(stage: str, message: str) -> None:
            _progress(job_id, stage, message)

        result = harness.execute_storyboard(session, on_progress)
        with JOBS_LOCK:
            JOBS[job_id].update(status="done", stage="done", message="视频已生成", result=result)
    except Exception as exc:  # noqa: BLE001
        with JOBS_LOCK:
            JOBS[job_id].update(status="error", stage="error",
                                error=f"{exc}\n{traceback.format_exc()[-800:]}")


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj: dict) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8"))

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            return self._send(200, UI.encode("utf-8"), "text/html; charset=utf-8")
        if path == "/api/config":
            core = ["hyperframes", "hyperframes-cli", "hyperframes-registry",
                    "media-use", "reverse-any-video", "style-sampling"]
            missing = [s for s in core if not (Path.home() / ".workbuddy" / "skills" / s / "SKILL.md").exists()]
            return self._json(200, {
                "bailian": bailian.has_key(),
                "llm_model": os.environ.get("DASHSCOPE_LLM_MODEL", "qwen-plus"),
                "selected_harness": harness.select_harness("auto"),
                "cli_harnesses": harness.detect_harnesses(),
                "scenarios": list(scene_templates.SCENES),
                "missing_core_skills": missing,
            })
        if path.startswith("/api/status/"):
            jid = path.split("/")[-1]
            with JOBS_LOCK:
                job = JOBS.get(jid)
            if not job:
                return self._json(200, {"status": "error", "error": "未知任务"})
            public = {k: v for k, v in job.items() if k != "session"}
            return self._json(200, public)
        if path.startswith("/video/"):
            jid = path.split("/")[-1]
            f = ROOT / "jobs" / jid / "output.mp4"
            if not f.exists():
                return self._json(404, {"error": "视频尚未生成"})
            return self._send(200, f.read_bytes(), "video/mp4")
        return self._json(404, {"error": "not found"})

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length", 0))
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except json.JSONDecodeError:
            return self._json(400, {"error": "请求体不是合法 JSON"})

        if path == "/api/generate":
            material = str(body.get("material", "")).strip()
            if not material or not Path(material).exists():
                return self._json(400, {"error": "素材路径不存在"})
            jid = uuid.uuid4().hex[:10]
            with JOBS_LOCK:
                JOBS[jid] = {"status": "running", "stage": "queued", "message": "排队中"}
            threading.Thread(target=_plan_worker, args=(jid, body), daemon=True).start()
            return self._json(200, {"job_id": jid})

        if path.startswith("/api/confirm/"):
            jid = path.split("/")[-1]
            with JOBS_LOCK:
                job = JOBS.get(jid)
            if not job or job.get("status") != "awaiting_confirmation":
                return self._json(400, {"error": "任务不在等待确认状态"})
            session = job.get("session")
            sb = body.get("storyboard")
            if sb:
                try:
                    sb = harness._validate_storyboard(sb, (job.get("material") or {}).get("duration", 41.0))
                    session["ctx"].storyboard = sb
                    (ROOT / "jobs" / jid / "STORYBOARD.json").write_text(
                        json.dumps(sb, ensure_ascii=False, indent=2), encoding="utf-8"
                    )
                except Exception as exc:  # noqa: BLE001
                    return self._json(400, {"error": f"分镜校验失败：{exc}"})
            with JOBS_LOCK:
                JOBS[jid].update(status="running", stage="build", message="已确认，开始合成与渲染")
            threading.Thread(target=_execute_worker, args=(jid, session), daemon=True).start()
            return self._json(200, {"job_id": jid, "ok": True})

        return self._json(404, {"error": "not found"})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8765"))
    print(f"视频制作智能体已启动：http://127.0.0.1:{port}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
