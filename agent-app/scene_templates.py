"""四类视频场景的分镜模板与叙事骨架。

场景：knowledge（知识科普）、microcourse（微课生成）、story（小故事）、ad（广告宣传）。
模板只提供结构与视觉规范，不虚构素材事实；具体文案必须由素材内容或用户确认的分镜提供。
"""
from __future__ import annotations

from typing import Any

SCENES: dict[str, dict[str, Any]] = {
    "knowledge": {
        "label": "知识科普",
        "goal": "让观众用一个清晰类比记住一个概念",
        "palette": {"yellow": "#FFD400", "black": "#111111", "blue": "#1A5BE0", "red": "#E1251B"},
        "beats": ["提问钩子", "概念定义", "要点拆解 1", "要点拆解 2", "常见误区", "一句话总结"],
        "pacing": "前 3 秒抛出问题，中段每镜 5–7 秒讲清一个要点，结尾稳住 6 秒",
        "safety": "定义与要点必须来自素材；不得补造数据、出处或专家引语",
        "hero_rule": "每镜只放一个概念词或一句结论，最多两行，每行不超过 10 个汉字",
    },
    "microcourse": {
        "label": "微课生成",
        "goal": "完成一个可复述的知识点闭环：目标 → 讲解 → 练习 → 答案",
        "palette": {"yellow": "#FFD400", "black": "#111111", "blue": "#1A5BE0", "white": "#FFFFFF"},
        "beats": ["学习目标", "知识点 1", "知识点 2", "随堂练习", "答案解析", "课堂小结"],
        "pacing": "每镜 5–8 秒，讲解段留足阅读时间，练习段停顿 1 秒后再出答案",
        "safety": "练习题与答案必须能由素材直接推出，不引入外部知识",
        "hero_rule": "每镜带步骤编号（01/02…），标题用「动词 + 对象」结构",
    },
    "story": {
        "label": "小故事",
        "goal": "让观众跟随人物经历一次转折，并记住最后一句金句",
        "palette": {"yellow": "#FFD400", "black": "#111111", "red": "#E1251B", "blue": "#1A5BE0"},
        "beats": ["开场铺垫", "冲突出现", "情绪推高", "关键转折", "结局落点", "余味金句"],
        "pacing": "铺垫稍慢 4–6 秒，冲突与转折加快到 3–5 秒，结局留出 6 秒",
        "safety": "人物、时间、地点、对白只能来自素材，不臆造心理活动",
        "hero_rule": "用人物原话或短句作主标题，避免概括性大段文字",
    },
    "ad": {
        "label": "广告宣传",
        "goal": "让观众记住一个卖点并产生一次明确行动",
        "palette": {"red": "#E1251B", "yellow": "#FFD400", "black": "#111111", "blue": "#1A5BE0"},
        "beats": ["痛点开场", "产品/主题亮相", "核心卖点 1", "核心卖点 2", "使用场景", "行动号召 CTA"],
        "pacing": "前 3 秒抓注意力，中段每镜 3–5 秒，CTA 至少停留 6 秒",
        "safety": "不虚构价格、功效、认证或促销信息；卖点必须出自素材",
        "hero_rule": "大字报式主标题 + 短副标题，CTA 用祈使句",
    },
}


def system_guidance(scenario: str = "auto", duration: float = 41.0) -> str:
    """生成注入 harness 系统提示词的场景规范。"""
    if scenario == "auto":
        hint = "根据素材内容自行判断最贴合的场景类型：" + "、".join(
            f"{k}={v['label']}" for k, v in SCENES.items()
        )
    else:
        t = SCENES.get(scenario, SCENES["knowledge"])
        hint = (
            f"场景类型：{t['label']}（{scenario}）\n"
            f"叙事节拍：{' → '.join(t['beats'])}\n"
            f"节奏：{t['pacing']}\n"
            f"主标题规则：{t['hero_rule']}\n"
            f"事实约束：{t['safety']}\n"
            f"配色：{t['palette']}"
        )
    return (
        "你是短视频分镜导演，遵循 HyperFrames 竖屏合成规范（1080x1920，安全区 x∈[140,780]、y∈[300,1200]）。\n"
        f"目标时长：{duration:.1f} 秒。\n"
        f"{hint}\n"
        "硬性要求：\n"
        "1. 只能使用素材中出现的事实、数字、人名与原话，绝不虚构。\n"
        "2. 每个场景的 hero 最多两行、每行不超过 10 个汉字；caption 最多 3 行、每行不超过 14 个汉字。\n"
        "3. 每镜必须有 narration（中文旁白），长度与该镜时长匹配（约每秒 4–5 字）。\n"
        "4. bg 在 #FFD400 / #111111 / #E1251B / #1A5BE0 之间轮换，避免连续两镜同色。\n"
        "5. 必须通过工具 write_storyboard 提交分镜，再通过 run_check / render_video 迭代交付，不要只输出文字。"
    )


def storyboard_from_seed(seed: dict[str, Any], scenario: str = "story") -> dict[str, Any]:
    """基于用户确认或演示分镜生成规范化分镜，保持事实内容不变。"""
    t = SCENES.get(scenario, SCENES["story"])
    sb = dict(seed)
    sb["scenario"] = scenario
    sb["scenario_label"] = t["label"]
    sb.setdefault("title", t["label"])
    sb.setdefault("goal", t["goal"])
    sb.setdefault("palette", t["palette"])
    sb["duration"] = float(sb.get("duration") or sum(float(s["duration"]) for s in sb["scenes"]))
    for idx, sc in enumerate(sb["scenes"]):
        sc.setdefault("id", f"s{idx + 1}")
        sc.setdefault("accent", "")
        sc.setdefault("icon", "none")
    return sb
