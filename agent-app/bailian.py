"""阿里云百炼（Model Studio）LLM 与 CosyVoice TTS 接入。

环境变量：
  DASHSCOPE_API_KEY            百炼 API Key（必填才能调用云端模型）
  DASHSCOPE_LLM_MODEL          默认 qwen-plus
  DASHSCOPE_BASE_URL           默认 https://dashscope.aliyuncs.com/compatible-mode/v1
  DASHSCOPE_TTS_MODEL          默认 cosyvoice-v3-flash
  DASHSCOPE_TTS_VOICE          默认 longanyang
  DASHSCOPE_WORKSPACE_ID       百炼业务空间 ID，用于拼接 TTS 域名
  DASHSCOPE_TTS_ENDPOINT       完整覆盖 TTS 地址（优先于 WorkspaceId）
"""
from __future__ import annotations

import base64
import json
import os
import urllib.request
from typing import Any

LLM_SYSTEM_PROMPT = """你是短视频分镜导演。根据给定的素材分析信息，输出严格 JSON（不要 Markdown 代码块）：
{
  "title": "视频标题",
  "goal": "一句话说明观众看完记住什么",
  "duration": 41,
  "palette": {"yellow": "#FFD400", "black": "#111111", "red": "#E1251B", "blue": "#1A5BE0"},
  "scenes": [
    {
      "id": "s1", "start": 0, "duration": 3.5, "bg": "#FFD400",
      "hero": "最多两行的巨型标题，用 \\n 换行",
      "accent": "副标题或强调词，可为空",
      "caption": "底部同步字幕，最多 3 行，用 \\n 换行",
      "narration": "这一镜的中文旁白，必须忠于素材事实，不虚构",
      "icon": "none | coffee | street | ruler | bubbles"
    }
  ]
}
硬性要求：
1. 只使用素材中出现的事实、数字、人名与原话，绝不新增未提及的信息。
2. 竖屏 1080x1920，文字每行不超过 10 个汉字，安全区 x∈[140,780]。
3. 每镜 2.5–9 秒，总时长与素材时长一致。
4. 镜头之间底色要有变化，节奏前快后稳。
"""


def has_key() -> bool:
    return bool(os.environ.get("DASHSCOPE_API_KEY", "").strip())


def _post_json(url: str, payload: dict, headers: dict, timeout: int = 90) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def generate_storyboard(material_info: dict[str, Any], extra_prompt: str = "") -> dict:
    """调用百炼 qwen-plus 生成结构化分镜。无 API Key 时抛出 RuntimeError。"""
    key = os.environ.get("DASHSCOPE_API_KEY", "").strip()
    if not key:
        raise RuntimeError("未设置 DASHSCOPE_API_KEY，无法调用阿里云百炼")
    base = os.environ.get("DASHSCOPE_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1").rstrip("/")
    model = os.environ.get("DASHSCOPE_LLM_MODEL", "qwen-plus")
    user_content = "素材分析：\n" + json.dumps(material_info, ensure_ascii=False, indent=2)
    if extra_prompt:
        user_content += "\n\n用户补充要求：" + extra_prompt
    resp = _post_json(
        f"{base}/chat/completions",
        {
            "model": model,
            "messages": [
                {"role": "system", "content": LLM_SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0.4,
        },
        {"Authorization": f"Bearer {key}"},
    )
    raw = resp["choices"][0]["message"]["content"]
    return json.loads(raw)


def chat_with_tools(messages: list[dict], tools: list[dict], max_tokens: int = 2048) -> dict:
    """调用百炼 OpenAI 兼容接口的 tool-calling 能力，返回完整 assistant message。"""
    key = os.environ.get("DASHSCOPE_API_KEY", "").strip()
    if not key:
        raise RuntimeError("未设置 DASHSCOPE_API_KEY，无法调用百炼 agent harness")
    base = os.environ.get("DASHSCOPE_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1").rstrip("/")
    model = os.environ.get("DASHSCOPE_LLM_MODEL", "qwen-plus")
    resp = _post_json(
        f"{base}/chat/completions",
        {
            "model": model,
            "messages": messages,
            "tools": tools,
            "tool_choice": "auto",
            "max_tokens": max_tokens,
            "temperature": 0.3,
        },
        {"Authorization": f"Bearer {key}"},
        timeout=120,
    )
    return resp["choices"][0]["message"]


def tts_cosyvoice(text: str, out_path: str, rate: float = 1.15) -> str:
    """调用百炼 CosyVoice 非流式语音合成，写入 out_path 并返回路径。"""
    key = os.environ.get("DASHSCOPE_API_KEY", "").strip()
    if not key:
        raise RuntimeError("未设置 DASHSCOPE_API_KEY，无法调用百炼 CosyVoice")
    workspace = os.environ.get("DASHSCOPE_WORKSPACE_ID", "").strip()
    endpoint = os.environ.get("DASHSCOPE_TTS_ENDPOINT", "").strip()
    if not endpoint:
        host = f"{workspace}.cn-beijing.maas.aliyuncs.com" if workspace else "cn-beijing.maas.aliyuncs.com"
        endpoint = f"https://{host}/api/v1/services/audio/tts/SpeechSynthesizer"
    model = os.environ.get("DASHSCOPE_TTS_MODEL", "cosyvoice-v3-flash")
    voice = os.environ.get("DASHSCOPE_TTS_VOICE", "longanyang")
    resp = _post_json(
        endpoint,
        {
            "model": model,
            "input": {
                "text": text,
                "voice": voice,
                "format": "wav",
                "sample_rate": 24000,
                "rate": rate,
            },
        },
        {"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        timeout=120,
    )
    output = resp.get("output", {})
    audio = output.get("audio", {})
    if isinstance(audio, dict):
        if audio.get("data"):
            with open(out_path, "wb") as f:
                f.write(base64.b64decode(audio["data"]))
            return out_path
        audio_url = audio.get("url")
    else:
        audio_url = None
    audio_url = audio_url or output.get("audio_url")
    if audio_url:
        with urllib.request.urlopen(audio_url, timeout=120) as r:
            with open(out_path, "wb") as f:
                f.write(r.read())
        return out_path
    raise RuntimeError(f"百炼 TTS 未返回音频：{json.dumps(resp, ensure_ascii=False)[:400]}")
