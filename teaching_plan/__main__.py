"""python -m teaching_plan [计划文件] [参数]"""

import argparse
import json
from pathlib import Path
import sys

from . import analyze, load_plan, PlanError

DEFAULT_PLAN = Path(__file__).resolve().parent.parent / "examples" / "workshop.json"


def describe(report):
    print(
        f"候选 {report['selected']} 入选，共 {len(report['tasks'])} 个任务，{len(report['edges'])} 条依赖。"
    )
    for candidate in report["candidates"]:
        diagnosis = ", ".join(candidate["after"]) if candidate["after"] else "通过"
        print(
            f"  方案 {candidate['candidate']}  修复前 {len(candidate['before'])} 类问题  修复后 {diagnosis}"
        )
    print("\n就绪重放（假定每批任务成功）")
    schedule = report["schedule"]
    for event in schedule["events"]:
        if "ready" in event:
            print("  可并行  " + " / ".join(event["ready"]))
        else:
            print("  已到达  " + " / ".join(event["arrive"]))
    if schedule["pending"]:
        print("  未执行  " + " / ".join(schedule["pending"]))
        for name, kinds in schedule["blocked_by"].items():
            print(f"  {name} 直接等待 " + ", ".join(kinds))
    print(
        f"  结构波宽 {schedule['structural_parallelism']}，预留上限 "
        f"{schedule['logical_upper']} 次逻辑调用 / {schedule['physical_upper']} 次尝试 / "
        f"{schedule['token_upper']} 个令牌。"
    )
    risk = report["risk_if_inputs_arrive"]
    print(f"\n假设材料齐备后的加权交付预测（复核预算 {risk['budget']:g}）")
    rows = [("基线", risk["baseline"]), ("贪心", risk["greedy"])]
    if "comparison" in risk:
        other = risk["comparison"]
        rows.extend([("穷举", other["optimum"]), ("影响度", other["influence_strategy"])])
    for label, row in rows:
        m = row["metrics"]
        print(
            f"  {label}  正确 {m['correct']:.2%}  错误 {m['wrong']:.2%}  暂缓 {m['held']:.2%}"
            f"  损失 {m['loss']:.6f}  计划成本 {row['planned_cost']:g}  期望成本 {m['cost']:.3f}"
        )
    for node, action in risk["greedy"]["actions"].items():
        print(f"  {node:<14} {action}")
    if "simulation" in risk:
        sim = risk["simulation"]
        print(
            f"  模拟 {sim['trials']} 次，错误 {sim['wrong_delivery']:.2%}，暂缓 {sim['held_for_review']:.2%}。"
        )


def main(argv=None):
    parser = argparse.ArgumentParser(description="重放教学任务图，在合成风险模型下选择复核强度。")
    parser.add_argument("file", nargs="?", type=Path, default=DEFAULT_PLAN, help="UTF-8 JSON 计划")
    parser.add_argument("--budget", type=float, default=3, help="计划复核预算，默认 3")
    parser.add_argument(
        "--arrive", action="append", default=[], help="停滞后到达的外部资源种类，可重复传入不同种类"
    )
    parser.add_argument("--compare", action="store_true", help="增加穷举和影响度策略比较")
    parser.add_argument("--trials", type=int, default=0, help="随机模拟次数，最多 100000")
    parser.add_argument("--json", action="store_true", help="输出完整 JSON")
    args = parser.parse_args(argv)
    try:
        report = analyze(
            load_plan(args.file),
            budget=args.budget,
            arrive=args.arrive,
            compare=args.compare,
            trials=args.trials,
        )
    except PlanError as exc:
        message = json.dumps({"error": str(exc)}, ensure_ascii=False) if args.json else str(exc)
        print(message, file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    else:
        describe(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
