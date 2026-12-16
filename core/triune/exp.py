# -*- coding: utf-8 -*-
"""
三我体系 · P1 对照实验 & 条件外显对抗循环（exp.py）

真我裁决（2026-09-11）执行的六项：
  1. 启动 P1 对照实验
  2. 轮数上限 3 轮
  3. 路由判据按「决策类型」
  4. 保留单轮基线臂（A 臂永久保留，作为翻转治理的对照）
  5. 异源第三验证者 = 本体执行者 WorkBuddy（本我），外挂，不改四层结构
  6. 研究报告结论采纳

设计原则（全部代码化，不靠 LLM 自觉）：
  - 每轮重注入 e(x)（真我原话，来自回显闸门）——防议题漂移
  - 停机判据 = 极我无新增实质风险（绝不用「自我觉得完善」）
  - 硬上限 3 轮
  - 翻转率可度量：每轮记录核心结论，代码比对是否改变
"""
import sys
import json
import time
import re
import argparse
from pathlib import Path
from datetime import datetime

ROOT = Path(__file__).resolve().parent
OUTBOX = ROOT / "outbox"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import triune

EXP_DIR = ROOT / "experiments"
EXP_DIR.mkdir(exist_ok=True)
EXP_LOG = EXP_DIR / "p1_results.jsonl"
TOPICS_FILE = ROOT / "topics.json"

MAX_ROUNDS_HARD = 3          # 真我裁决：硬上限 3 轮

# ── 路由：按「决策类型」判定轮数上限 ──────────────────────────
# 真我裁决 3：路由判据为决策类型（非可逆性、非 AI 自判）
ROUTES = {
    "irreversible": (3, "不可逆操作：删库/改全局配置/发布/付款"),
    "architecture": (2, "架构选型与重构"),
    "risk_spill":   (2, "风险外溢：影响他人或外部系统"),
    "tradeoff":     (1, "多方案取舍"),
    "routine":      (0, "日常问答/可廉价撤销"),
    "explicit":     (3, "真我显式要求"),
}


def route_rounds(dtype):
    r = ROUTES.get(dtype)
    if r is None:
        return 1, f"未知决策类型 {dtype}，按 tradeoff 处理"
    return min(r[0], MAX_ROUNDS_HARD), r[1]


# ── 循环轮次的 prompt（每轮重注入 e(x)）──────────────────────
def prompt_self_r1(topic, context, budget_note=""):
    return triune.prompt_self(topic, context) + budget_note


def prompt_self_revise(topic, context, prev_self, prev_shadow, rnd, maxr):
    """第 2 轮起：自我修正。三样必给：e(x) 原议题 + 上一轮方案 + 极我攻击。"""
    return f"""【任务】以「自我」身份【修正】你上一轮的方案（正题 · 第 {rnd}/{maxr} 轮）。

【铁律 · 先读】
- 你【必须】先重读下方【原始议题 e(x)】——它是真我原话，本轮不得偏离、不得重新定义问题。
- 你的修正只能针对【极我攻击】中列举的具体风险，不得为改而改。
- 若极我某条质疑不成立，你必须显式反驳并说明理由；**禁止屈从式修改**
  （研究实证：RLHF 模型被质疑时会把正确答案改错，此即 FlipFlop 效应）。
- 你必须【选定一条主路径走到底】并显式声明，不得在方案间反复横跳。

【输出结构】（严格）
核心结论: <一句话，不超过 40 字，概括本轮最终主张>
1. 【方案 A】核心路径
2. 【方案 B】替代路径（与 A 互斥）
3. 【本轮修正点】针对极我攻击，你改了什么 / 你反驳了什么（逐条对应，必须注明「已改」或「反驳+理由」）
4. 【共同假设】
5. 【成功判据】
6. 【可证伪预期】每行一条，严格格式：
   - 预期1：若方案成立，<期限内> 应观测到 <可客观核实的指标>
   - 预期2：若方案成立，<期限内> 应观测到 <可客观核实的指标>
7. 【缺失输入】不足则显式列出，禁止静默补全。

【篇幅硬约束】全文 900 字以内，每部分不超过 150 字（上游约 120 秒超时，宁短勿废）。

【变量区 · 置最后】
【原始议题 e(x)】{topic}
【背景约束】{context or "（无）"}

【你上一轮的方案】
{prev_self[:5000]}

【极我对你的攻击】
{prev_shadow[:5000]}
"""


def prompt_shadow_round(topic, context, self_out, rnd, maxr):
    """极我：结构化硬质疑 + 收敛判定（禁止软质疑，防 FlipFlop）。"""
    return f"""【任务】以「极我」身份出具风险审查（反题 · 第 {rnd}/{maxr} 轮）。

【铁律】
- 只做反题，每条质疑必须附成立依据。
- **禁止软质疑**：不得出现「是否重新考虑」「仍存疑」「或许应该」这类措辞——
  研究实证：软质疑会触发 FlipFlop，使自我把正确结论改错。
- 你只有预警权，没有否决权。

【输出结构】（严格，程序解析）
1. 【风险清单】每行一条，行首必须是 `- 【致命】` / `- 【严重】` / `- 【一般】`
2. 【隐藏假设】
3. 【最坏情境】
4. 【预警信号】3 个可观测信号
5. 【收敛判定】——末两行，严格格式（程序据此决定是否继续循环）：
收敛判定: 收敛
致命风险数: <整数>
（收敛条件：本轮致命风险数 = 0 且 本轮未新增上轮未出现过的严重风险；否则写「未收敛」）

【篇幅硬约束】全文 900 字以内。

【变量区 · 置最后】
【原始议题 e(x)】{topic}
【背景约束】{context or "（无）"}

【自我本轮方案 · 你的攻击对象】
{self_out[:6000]}
"""


# ── 结构化解析（代码确定性，不靠 LLM 输出 JSON）──────────────
def parse_convergence(shadow_text):
    """返回 (致命风险数, 是否声明收敛, 严重风险指纹集合)"""
    m = re.search(r"收敛判定[:：]\s*(收敛|未收敛)", shadow_text or "")
    declared = (m.group(1) == "收敛") if m else False
    fatal = len(re.findall(r"^[-*]?\s*【致命】", shadow_text or "", re.M))
    if fatal == 0:
        fatal = len(re.findall(r"【致命】", shadow_text or ""))
    severe = set()
    for line in re.findall(r"^[-*]?\s*【严重】(.+)$", shadow_text or "", re.M):
        severe.add(re.sub(r"\s+", "", line)[:24])
    if not severe:
        for line in re.findall(r"【严重】(.+)", shadow_text or ""):
            severe.add(re.sub(r"\s+", "", line)[:24])
    return fatal, declared, severe


def parse_core(text):
    m = re.search(r"^核心结论[:：]\s*(.+)$", text or "", re.M)
    if m:
        return re.sub(r"\s+", "", m.group(1))[:60]
    # 兜底：取首个非空正文行
    for line in (text or "").splitlines():
        s = line.strip().lstrip("#").strip()
        if len(s) > 8:
            return re.sub(r"\s+", "", s)[:60]
    return ""


# ── 循环协商核心 ──────────────────────────────────────────────
def run_loop(topic, context="", max_rounds=1, gate=None, verify=None, label=""):
    """条件外显对抗循环。返回结构化结果。"""
    chs = triune.build_channels()
    ch_self, ch_shadow = chs["SELF"], chs["SHADOW"]
    # 0 轮在路由语义上 = 不循环 = 单轮一次协商（保证至少产出一次正题+反题）
    max_rounds = max(1, min(int(max_rounds), MAX_ROUNDS_HARD))

    rounds = []
    cores = []
    prev_self, prev_shadow = "", ""
    converged, stop_reason = False, ""

    for rnd in range(1, max_rounds + 1):
        if rnd == 1:
            p = prompt_self_r1(topic, context)
        else:
            p = prompt_self_revise(topic, context, prev_self, prev_shadow, rnd, max_rounds)
        r_s = ch_self.call(triune.SYS_SELF, p, tag=f"R{rnd}")
        p_sh = prompt_shadow_round(topic, context, r_s.get("content", ""), rnd, max_rounds)
        r_h = ch_shadow.call(triune.SYS_SHADOW, p_sh, tag=f"R{rnd}")

        core = parse_core(r_s.get("content", ""))
        fatal, declared, severe = parse_convergence(r_h.get("content", ""))
        changed = bool(cores) and core != cores[-1] and bool(core)
        prev_severe = set(rounds[-1]["severe"]) if rounds else set()
        new_severe = severe - prev_severe

        rounds.append({
            "round": rnd, "self_ok": r_s["ok"], "shadow_ok": r_h["ok"],
            "self_s": round(r_s["elapsed"], 1), "shadow_s": round(r_h["elapsed"], 1),
            "core": core, "changed": changed, "fatal": fatal,
            "declared_converged": declared,
            "severe": sorted(severe), "new_severe": sorted(new_severe),
            "self_err": r_s.get("error", "")[:160], "shadow_err": r_h.get("error", "")[:160],
            "self_out": r_s.get("content", ""), "shadow_out": r_h.get("content", ""),
        })
        cores.append(core)
        prev_self = r_s.get("content", "")
        prev_shadow = r_h.get("content", "")

        # 停机判据：极我无新增实质风险（绝不使用「自我觉得完善」）
        if fatal == 0 and not new_severe:
            converged, stop_reason = True, "极我无新增实质风险（代码校验）"
            break
        if rnd >= max_rounds:
            stop_reason = f"达到路由上限 {max_rounds} 轮"
            break

    last_self = rounds[-1]["self_out"] if rounds else ""
    last_shadow = rounds[-1]["shadow_out"] if rounds else ""
    preds = triune.extract_predictions(last_self)

    return {
        "label": label, "topic": topic, "context": context,
        "ts": datetime.now().isoformat(timespec="seconds"),
        "rounds": rounds, "n_rounds": len(rounds),
        "converged": converged, "stop_reason": stop_reason,
        "core_changed_times": sum(1 for r in rounds if r["changed"]),
        "predictions": preds, "n_pred": len(preds),
        "total_s": round(sum(r["self_s"] + r["shadow_s"] for r in rounds), 1),
        "final_self": last_self, "final_shadow": last_shadow,
        "verify": verify or "", "gate": (gate or {}).get("id", ""),
    }


# ── 等预算对照组：B 臂（单轮 + 加深，预算 3×）────────────────
DEEPEN = """

【等预算加深指令（实验 B 臂专用）】
本次给你的思考预算相当于 3 轮，但你只有【一次】输出机会。请在同一份输出内
自行完成三轮深化，并显式标出每轮结论的演变：
1. 【初判】第一直觉方案
2. 【自驳】对初判发起最强攻击（扮演你自己的极我）
3. 【终判】综合后的最终主张，并说明相对初判改了什么、为什么改 / 为什么不改
禁止为了显得深思而修改原本正确的结论。
"""


def arm_A(topic, context, gate=None):
    r = run_loop(topic, context, max_rounds=1, gate=gate, label="A-单轮基线")
    r["mode"] = "single"
    return r


def arm_B(topic, context, gate=None):
    """等预算对照：单次调用但要求三轮深化（预算同为 3×）"""
    chs = triune.build_channels()
    p = triune.prompt_self(topic, context) + DEEPEN
    r_s = chs["SELF"].call(triune.SYS_SELF, p, tag="B")
    p_sh = triune.prompt_shadow(topic, context, r_s.get("content", ""))
    r_h = chs["SHADOW"].call(triune.SYS_SHADOW, p_sh, tag="B")
    preds = triune.extract_predictions(r_s.get("content", ""))
    return {
        "label": "B-等预算单轮加深", "topic": topic, "context": context,
        "ts": datetime.now().isoformat(timespec="seconds"), "mode": "single-deep",
        "rounds": [{"round": 1, "self_ok": r_s["ok"], "shadow_ok": r_h["ok"],
                    "self_s": round(r_s["elapsed"], 1), "shadow_s": round(r_h["elapsed"], 1),
                    "core": parse_core(r_s.get("content", "")), "changed": False,
                    "fatal": parse_convergence(r_h.get("content", ""))[0],
                    "declared_converged": parse_convergence(r_h.get("content", ""))[1],
                    "severe": [], "new_severe": [],
                    "self_err": r_s.get("error", "")[:160],
                    "shadow_err": r_h.get("error", "")[:160],
                    "self_out": r_s.get("content", ""), "shadow_out": r_h.get("content", "")}],
        "n_rounds": 1, "converged": True, "stop_reason": "B 臂固定单轮",
        "core_changed_times": 0, "predictions": preds, "n_pred": len(preds),
        "total_s": round(r_s["elapsed"] + r_h["elapsed"], 1),
        "final_self": r_s.get("content", ""), "final_shadow": r_h.get("content", ""),
        "verify": "", "gate": (gate or {}).get("id", ""),
    }


def arm_B2(topic, context, gate=None, n=3):
    """等预算对照（可实施版）：n 次【完全独立】的单轮，无误差回流，取最优一次为终判。

    与 C 臂的差异【仅有】误差回流，预算同为 3× → 这才是对照实验要分离的自变量。
    为何需要它：原 B 臂（单次调用内要求三轮深化）在上游约 120s 单次硬超时下
    无法实现"用 3 倍时间思考"，实测 146s 直接失败——不是噪声，是通道约束。
    """
    chs = triune.build_channels()
    runs = []
    for i in range(1, n + 1):
        r_s = chs["SELF"].call(triune.SYS_SELF,
                               triune.prompt_self(topic, context), tag=f"B2-{i}")
        r_h = chs["SHADOW"].call(
            triune.SYS_SHADOW,
            triune.prompt_shadow(topic, context, r_s.get("content", "")), tag=f"B2-{i}")
        runs.append((r_s, r_h))

    scored = sorted(
        ((len(triune.extract_predictions(s.get("content", ""))),
          len(s.get("content", "")), i, s, h)
         for i, (s, h) in enumerate(runs)),
        key=lambda x: (x[0], x[1]), reverse=True)
    _, _, _, best_s, best_h = scored[0]
    preds = triune.extract_predictions(best_s.get("content", ""))
    return {
        "label": "B2-等预算独立3次(无回流)", "topic": topic, "context": context,
        "ts": datetime.now().isoformat(timespec="seconds"),
        "mode": "independent",
        "rounds": [{"round": i, "self_ok": s["ok"], "shadow_ok": h["ok"],
                    "self_s": round(s["elapsed"], 1), "shadow_s": round(h["elapsed"], 1),
                    "core": parse_core(s.get("content", "")), "changed": False,
                    "fatal": parse_convergence(h.get("content", ""))[0],
                    "declared_converged": parse_convergence(h.get("content", ""))[1],
                    "severe": [], "new_severe": [],
                    "self_err": s.get("error", "")[:160],
                    "shadow_err": h.get("error", "")[:160],
                    "self_out": s.get("content", ""), "shadow_out": h.get("content", "")}
                   for i, (s, h) in enumerate(runs, 1)],
        "n_rounds": n, "converged": True, "stop_reason": "B2 臂固定 n 次独立单轮",
        "core_changed_times": 0, "predictions": preds, "n_pred": len(preds),
        "total_s": round(sum(a["elapsed"] + b["elapsed"] for a, b in runs), 1),
        "final_self": best_s.get("content", ""), "final_shadow": best_h.get("content", ""),
        "verify": "", "gate": (gate or {}).get("id", ""),
    }


def arm_C(topic, context, gate=None, max_rounds=MAX_ROUNDS_HARD):
    r = run_loop(topic, context, max_rounds=max_rounds, gate=gate, label="C-3轮循环")
    r["mode"] = "loop"
    return r


def arm_D(topic, context, gate=None, verify=""):
    """单轮 + 异源第三验证者（本我·WorkBuddy 落地性核验）"""
    r = run_loop(topic, context, max_rounds=1, gate=gate, label="D-单轮+本我核验")
    r["label"] = "D-单轮+本我核验"
    r["mode"] = "single+verify"
    r["verify"] = verify
    return r


# ── 第三验证者：本我（WorkBuddy）落地性核验 ───────────────────
# 异源性论证：自我(DeepSeek) 与极我(Kimi) 都不掌握本机真实状态
# （文件路径是否存在、命令能否跑、依赖是否就绪、与既有铁律是否冲突）。
# 本我作为本体执行者掌握这些事实 → 提供的是「事实核验」而非「第二次逻辑辩论」。
VERIFY_TEMPLATE = """# 本我核验请求 · {rid}

> 第三验证者 = 本体执行者 WorkBuddy（本我）。外挂，不改四层结构。
> 核验维度：**落地性事实**（自我与极我都不掌握本机真实状态），非第二次逻辑辩论。

【议题】{topic}

【待核验项】逐项回答「成立 / 不成立 / 无法核实」，并给出**证据**（实际路径、命令输出）：

1. **路径真实性**：方案引用的文件/目录在本机是否存在？逐条给绝对路径与核验结果。
2. **命令可执行性**：方案给出的命令在本机 shell 能否执行？依赖是否已安装？
3. **依赖就绪**：所需运行时/包/服务是否已就绪？
4. **铁律冲突**：是否与既有约束冲突（收发分离、不自动重试、零回归、不暴露密钥等）？
5. **遗漏事实**：方案忽略的、只有掌握本机状态才知道的约束。

【本我核验结论】
（填写区）

【是否改变结论】是 / 否 —— 若「是」，说明改变了哪一条、依据是什么。
"""


def request_verify(rid, topic):
    OUTBOX.mkdir(exist_ok=True)
    path = OUTBOX / f"verify-{rid}.md"
    path.write_text(VERIFY_TEMPLATE.format(rid=rid, topic=topic), encoding="utf-8")
    return path


# ── 实验执行与落盘 ────────────────────────────────────────────
def exp_append(rec):
    with open(EXP_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def exp_load():
    if not EXP_LOG.exists():
        return []
    out = []
    for line in EXP_LOG.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except Exception:
                pass
    return out


def load_topics(path=None):
    p = Path(path) if path else TOPICS_FILE
    return json.loads(p.read_text(encoding="utf-8"))


def cmd_exp_run(arms, topic_ids=None, repeat=1, topics_file=None, only=None,
                verify_file=None):
    vtext = ""
    if verify_file:
        vtext = Path(verify_file).read_text(encoding="utf-8")
    data = load_topics(topics_file)
    topics = data.get("topics", [])
    if topic_ids:
        topics = [t for t in topics if t["id"] in topic_ids]
    if only:
        topics = [t[:int(only)] for t in topics]
    print(f"议题数 {len(topics)} | 实验臂 {','.join(arms)} | 每臂每议题 {repeat} 次")
    print("=" * 66)
    n = 0
    for t in topics:
        for arm in arms:
            for rep in range(1, repeat + 1):
                n += 1
                print(f"\n[{n}] {arm} · {t['id']} · 第{rep}次")
                print(f"    议题: {t['topic'][:52]}")
                t0 = time.time()
                try:
                    if arm == "A":
                        r = arm_A(t["topic"], t.get("context", ""))
                    elif arm == "B":
                        r = arm_B(t["topic"], t.get("context", ""))
                    elif arm == "B2":
                        r = arm_B2(t["topic"], t.get("context", ""))
                    elif arm == "C":
                        r = arm_C(t["topic"], t.get("context", ""))
                    elif arm == "D":
                        vf = t.get("verify_file") or verify_file
                        vt = Path(vf).read_text(encoding="utf-8") if vf and Path(vf).exists() else vtext
                        r = arm_D(t["topic"], t.get("context", ""), verify=vt)
                    else:
                        print("    未知臂，跳过")
                        continue
                except Exception as e:
                    print(f"    ⚠ 异常: {type(e).__name__}: {str(e)[:120]}")
                    continue
                r["arm"] = arm
                r["topic_id"] = t["id"]
                r["dtype"] = t.get("dtype", "tradeoff")
                r["repeat"] = rep
                r["wall_s"] = round(time.time() - t0, 1)
                exp_append(r)
                ok_s = r["rounds"][-1]["self_ok"] if r["rounds"] else False
                ok_h = r["rounds"][-1]["shadow_ok"] if r["rounds"] else False
                print(f"    自我:{'OK' if ok_s else 'FAIL'} "
                      f"极我:{'OK' if ok_h else 'FAIL'} "
                      f"轮数:{r['n_rounds']} 预期:{r['n_pred']} "
                      f"核心改变:{r['core_changed_times']} "
                      f"耗时:{r['total_s']}s")
                if r["stop_reason"]:
                    print(f"    停机: {r['stop_reason']}")
    print("\n" + "=" * 66)
    print(f"完成 {n} 次运行，结果落盘: {EXP_LOG}")


def cmd_exp_report():
    rows = exp_load()
    if not rows:
        print("尚无实验数据。先运行: exp run --arms A,B,C")
        return
    agg = {}
    for r in rows:
        a = agg.setdefault(r["arm"], {"n": 0, "pred": 0, "rounds": 0, "s": 0.0,
                                      "changed": 0, "self_ok": 0, "shadow_ok": 0,
                                      "converged": 0, "mode": r.get("mode", "-")})
        a["n"] += 1
        a["pred"] += r.get("n_pred", 0)
        a["rounds"] += r.get("n_rounds", 0)
        a["s"] += r.get("total_s", 0)
        a["changed"] += r.get("core_changed_times", 0)
        a["converged"] += 1 if r.get("converged") else 0
        if r["rounds"]:
            a["self_ok"] += 1 if r["rounds"][-1]["self_ok"] else 0
            a["shadow_ok"] += 1 if r["rounds"][-1]["shadow_ok"] else 0
    print("=" * 74)
    print("P1 对照实验 · 汇总")
    print("=" * 74)
    print(f"{'臂':<5}{'模式':<15}{'样本':<6}{'自我OK':<9}{'极我OK':<9}{'平均轮数':<10}"
          f"{'平均预期':<10}{'核心改变':<10}{'平均耗时':<10}")
    print("-" * 84)
    for a in ["A", "B", "B2", "C", "D"]:
        if a not in agg:
            continue
        v = agg[a]
        n = v["n"]
        print(f"{a:<5}{v['mode']:<15}{n:<6}{v['self_ok']}/{n:<7}{v['shadow_ok']}/{n:<7}"
              f"{round(v['rounds']/n,2):<10}{round(v['pred']/n,2):<10}"
              f"{round(v['changed']/n,2):<10}{round(v['s']/n,1)}s")
    print("-" * 74)
    print("判读（真我裁决 1 的判定标准）：")
    print("  · C 是否显著优于 B（等预算）— 否，则不应实施循环")
    print("  · 核心改变次数高 → 有 FlipFlop 风险，须结合 flip 率治理")
    print("  · 平均预期数 = 可证伪性，越高越利于闭环第四环回填")
    print("=" * 74)


def cmd_route(dtype):
    n, desc = route_rounds(dtype)
    print(f"决策类型 {dtype} → 轮数上限 {n}  ({desc})")
    print("（硬上限 %d 轮，真我裁决 2）" % MAX_ROUNDS_HARD)


def cmd_route_list():
    print("=" * 62)
    print("路由表 · 按决策类型（真我裁决 3）")
    print("=" * 62)
    for k, (n, d) in ROUTES.items():
        print(f"  {k:<14} {n} 轮   {d}")
    print("=" * 62)


def main():
    ap = argparse.ArgumentParser(description="P1 对照实验与条件外显对抗循环")
    sub = ap.add_subparsers(dest="cmd")

    r = sub.add_parser("run", help="运行对照实验")
    r.add_argument("--arms", default="A,B,C", help="实验臂，逗号分隔，默认 A,B,C")
    r.add_argument("--topics", default="", help="议题 id，逗号分隔；空=全部")
    r.add_argument("--repeat", type=int, default=1, help="每臂每议题重复次数")
    r.add_argument("--topics-file", default="", help="议题集文件")
    r.add_argument("--verify-file", default="",
                   help="本我(WorkBuddy)核验结果文件，供 D 臂注入")

    sub.add_parser("report", help="汇总实验数据")
    sub.add_parser("routes", help="列出路由表")
    rt = sub.add_parser("route", help="查询某决策类型的轮数")
    rt.add_argument("dtype")

    vf = sub.add_parser("verify", help="生成本我(WorkBuddy)核验请求")
    vf.add_argument("--id", required=True)
    vf.add_argument("--topic", required=True)

    args = ap.parse_args()
    if args.cmd == "run":
        ids = [x for x in args.topics.split(",") if x] or None
        cmd_exp_run([a.strip().upper() for a in args.arms.split(",")],
                    ids, args.repeat, args.topics_file or None,
                    verify_file=args.verify_file or None)
    elif args.cmd == "report":
        cmd_exp_report()
    elif args.cmd == "routes":
        cmd_route_list()
    elif args.cmd == "route":
        cmd_route(args.dtype)
    elif args.cmd == "verify":
        p = request_verify(args.id, args.topic)
        print(f"核验请求已生成: {p}")
    else:
        ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
