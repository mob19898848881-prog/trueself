"""Jev 快速裁决闸门（2026-09-26）

为什么需要它：
  完整三我协商要跑两个推理模型（实测单通道 30~125s，一轮 1~4 分钟），
  日常决策根本等不起。Jev 是**结构化判定**模型，一次请求 2~5 秒即可给出
  分区信号 + 方案选择 + 风险等级 + 置信度。

边界（红线，不得越过）：
  - 分区（红/黄/绿）**由本文件的代码规则判定**，不由模型自判（A4：
    被监督者不得自判是否需要被监督）。Jev 只提供**信号概率**。
  - 红区一律停等真我，本闸门**不得**给出可执行结论——只输出「须真我裁决」。
  - 本闸门是**辅裁决**：它提供建议与凭据，不替代真我裁决权（A1）。
  - oracle 不可用 = 不可判定，明示降级，绝不静默放行（A2）。

用法：
  python jev_gate.py --topic "是否…" --a "方案A…" --b "方案B…"
  python jev_gate.py --topic "是否…" --a "方案A…"          # 单方案
  python jev_gate.py --topic-file t.txt                    # 从文件读议题
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone

sys.stdout.reconfigure(encoding="utf-8")

import jev  # noqa: E402


def build_questions(has_b: bool) -> dict:
    q = {
        # ── 分区信号（只供代码判定，不由模型下结论）────────────────
        "irreversible": {
            "type": "noul",
            "instructions": "执行此方案是否造成不可逆后果（不可撤销、不可回滚、"
                            "已产生外部既成事实）？",
            "criteria": {"true": "不可逆或撤销代价极高", "false": "可逆、可回滚"},
        },
        "affects_others": {
            "type": "noul",
            "instructions": "此方案是否直接影响本人之外的其他人或外部系统"
                            "（对外发送、公开可见、动用他人资源）？",
            "criteria": {"true": "涉他人/外部", "false": "仅涉自身"},
        },
        "multi_solution": {
            "type": "noul",
            "instructions": "是否存在两个及以上互斥的合理方案（选了一个就不能选另一个）？",
            "criteria": {"true": "存在互斥方案", "false": "方案基本唯一"},
        },
        # ── 裁决实质 ────────────────────────────────────────
        "risk": {
            "type": "score",
            "instructions": "若按建议执行，最坏情况下的风险等级？",
            "criteria": ["1 可忽略", "2 可控", "3 需防护", "4 严重"],
        },
        "evidence": {
            "type": "score",
            "instructions": "方案的依据是否可核查（有实测、有出处、可验证）？",
            "criteria": ["1 纯推断无依据", "2 部分有依据",
                         "3 有依据但未独立复核", "4 有实测或可查出处"],
        },
    }
    if has_b:
        q["pick"] = {
            "type": "choice",
            "instructions": "在互斥方案中应当选哪一个？按「代价可控且可验证」择优。",
            "criteria": {"A": "方案A", "B": "方案B", "都不选": "两者都不可接受，须重新提案"},
        }
    else:
        q["go"] = {
            "type": "choice",
            "instructions": "该方案是否应当执行？",
            "criteria": {"执行": "可执行", "否决": "不应执行",
                         "补件": "条件不足，须补充材料再议"},
        }
    return q


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--topic", default="")
    ap.add_argument("--topic-file", default="")
    ap.add_argument("--a", default="")
    ap.add_argument("--b", default="")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    if args.topic_file:
        args.topic = open(args.topic_file, encoding="utf-8").read().strip()
    if not args.topic:
        print("缺议题：--topic 或 --topic-file")
        return 2

    state = f"【议题】\n{args.topic}\n\n【方案 A】\n{args.a or '（未给）'}"
    if args.b:
        state += f"\n\n【方案 B】\n{args.b}"

    qs = build_questions(bool(args.b))
    try:
        ans = jev.ask(state, qs, timeout=90.0)
    except Exception as e:
        print(f"裁决不可用（明示残缺，不静默放行）：{type(e).__name__}: {e}")
        return 3

    p_irr = ans["irreversible"]["noul"]
    p_oth = ans["affects_others"]["noul"]
    p_mul = ans["multi_solution"]["noul"]
    risk = ans["risk"]["score"]
    evid = ans["evidence"]["score"]

    # ── 分区由代码判定（A4）────────────────────────────────
    if p_irr >= 0.7 or p_oth >= 0.7:
        zone = "红"
        action = "停等真我裁决 —— 本闸门不给出可执行结论"
    elif p_mul >= 0.5:
        zone = "黄"
        pick = ans.get("pick", {})
        action = (f"预授权先行：建议 {pick.get('choice','')}"
                  f"（置信度 {pick.get('confidence')}），"
                  f"须带默认方案与回滚方式登记；真我未否决即执行")
    else:
        zone = "绿"
        go = ans.get("go", {})
        action = f"直接执行并留痕：{go.get('choice','')}（置信度 {go.get('confidence')}）"

    out = {
        "ts": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "topic": args.topic[:120],
        "oracle": {"model": jev.MODEL, "endpoint": jev.ENDPOINT},
        "信号": {"p_不可逆": p_irr, "p_涉他人": p_oth, "p_多方案": p_mul,
                 "风险等级": risk, "依据可核查度": evid},
        "分区": zone,
        "处置": action,
        "原始": ans,
        "声明": "辅裁决：提供建议与凭据，不替代真我裁决权；红区一律停等。",
    }

    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
    else:
        print("Jev 快速裁决闸门")
        print("=" * 60)
        print(f"议题：{args.topic[:80]}")
        print(f"信号：不可逆 {p_irr} / 涉他人 {p_oth} / 多方案 {p_mul} "
              f"/ 风险 {risk} / 依据 {evid}")
        print(f"分区：{zone}")
        print(f"处置：{action}")
        print(f"声明：{out['声明']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
