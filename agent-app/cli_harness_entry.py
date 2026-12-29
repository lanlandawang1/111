"""供外部 CLI harness（codex / opencode / claude / pi）调用的确定性执行入口。

外部 CLI 负责分析素材、决定场景与补充要求，然后调用本脚本驱动
ToolRegistry + HyperFrames 流水线产出 output.mp4；避免让 LLM 手写 HTML 合成导致
check/lint 失败，同时保留 agent 的决策与工具调用链路。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import harness  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser(description="Video making agent CLI entry")
    p.add_argument("--material", required=True)
    p.add_argument("--work-dir", required=True)
    p.add_argument("--scenario", default="auto")
    p.add_argument("--extra-prompt", default="")
    p.add_argument("--inner-harness", default="auto", choices=["auto", "bailian", "local"])
    args = p.parse_args()

    result = harness.run_harness(
        material=args.material,
        work_dir=args.work_dir,
        scenario=args.scenario,
        harness_type=args.inner_harness,
        extra_prompt=args.extra_prompt,
    )
    print(json.dumps({
        "ok": True,
        "output": result.get("output"),
        "material": result.get("material"),
        "trace": [t.get("tool") for t in result.get("trace", [])],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
