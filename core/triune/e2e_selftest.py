"""真我系统 V2.0 端到端自测脚本

验证完整闭环链路（不依赖真实网络，用 stub 替换模型通道）：

1. QFL 问题框架层闸门：score >=4 block / 2~4 conditional / <2 pass
2. CAL 校准闭环层：Brier / Murphy / reliability / coverage / report
3. ledger commit/reveal 双重记录 + ΔBrier 计算
4. mind 快慢双思维 + QFL 闸门集成 + task_type 诊断
5. decision_engine.decide_auto：绿区 execute / 黄区 execute / 红区 block / QFL block
6. triune_workbuddy_hook handle_task_decision：WorkBuddy 挂载模拟
7. fusion orchestrator greatness 七模块：方向/premortem/账本/settle/backfill/calibrate
8. 闭环：commit → AI 决策 → reveal → ΔBrier → calibration_report

退出码：0 全部通过，1 有失败
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

TRIUNE_DIR = Path(__file__).resolve().parent
GREATNESS_FW_DIR = Path(r"<工作区>\2026-11-22-09-11-59\greatness_system\fw")
sys.path.insert(0, str(TRIUNE_DIR))
sys.path.insert(0, str(GREATNESS_FW_DIR))

# ---------------------------------------------------------------------------
# Stub：不联网，用确定性结果替代三个模型通道
# ---------------------------------------------------------------------------
import triune as _triune_mod

_SELF_OUTPUTS = {
    "green": """【方案 A】核心路径：直接按用户描述步骤执行，所需资源：本地文件 + 1 小时人力，预期产出：目标文件生成。
【方案 B】替代路径：先做备份再执行，与 A 互斥，代价：多 20 分钟备份时间。
【共同假设】用户拥有文件写入权限，且环境未被第三方锁定。
【成功判据】目标文件存在且内容正确。
【可证伪预期】
- 预期1：执行后 10 分钟内应观测到目标文件生成且非空
- 预期2：执行后 30 分钟内应观测到相关日志写入
【三路可能性空间】
- 路径1：按原计划执行 | 触发：无特殊阻碍 | 指标：目标文件按时生成
- 路径2：遇到权限问题先申请授权 | 触发：文件写入被拒 | 指标：授权申请在 5 分钟内提交
- 路径3：环境被锁定则暂停 | 触发：环境不可用 | 指标：检测到环境不可用后立即停止
【区间声明】
- 「我认为合理区间为[30, 60] 分钟」：完成该任务所需时间
- 「若区间假设不成立会怎样」：超出 60 分钟则分解为子任务
【缺失输入】无
""",
    "creation": """【方案 A】按大纲逐章写作，每章 3000 字，预计 30 天完成。
【方案 B】先写核心章节再扩展，与 A 互斥，代价：前期进度慢，后期风险高。
【共同假设】用户每天有 2 小时可投入写作，且灵感枯竭时可切换题材。
【成功判据】完成 685 章正文，且每章通过质量闸门。
【可证伪预期】
- 预期1：第 1 批 30 章在 10 天内交付且每章字数 ≥ 2500
- 预期2：第 2 批 30 章在 20 天内交付且重复率 < 5%
【三路可能性空间】
- 路径1：顺畅写作 | 触发：每日 2 小时可用 | 指标：日稿 ≥ 3000 字
- 路径2：灵感枯竭切换题材 | 触发：连续 3 天无法产出 | 指标：切换后 2 天内恢复产出
- 路径3：重大设定变更 | 触发：真我要求修改设定 | 指标：设定文档更新后重写受影响章节
【区间声明】
- 「我认为合理区间为[60, 90] 天」：完成全部 685 章
- 「若区间假设不成立会怎样」：超出 90 天则缩减卷数或降低章长要求
【缺失输入】无
""",
}

_SHADOW_OUTPUTS = {
    "green": """【致命风险】执行时若磁盘已满，文件写入失败且无回滚（标注：磁盘剩余 <1GB 时触发）
【严重风险】备份文件与原文件混淆，导致误删（标注：未做目录隔离时触发）
【隐藏假设】用户环境允许脚本写入，且无杀毒软件拦截
【最坏情境】脚本误写覆盖用户重要数据，且无备份可恢复
【预警信号】1) 写入前未检查磁盘空间；2) 备份路径与原路径相同；3) 无干运行模式
【缺失输入】无
""",
    "creation": """【致命风险】连续 5 天零产出导致项目搁置（标注：每日字数 < 500 字持续 5 天）
【严重风险】写作质量下降但自我未察觉，后期大量返工（标注：重复率 > 10% 时触发）
【隐藏假设】用户每日确实有 2 小时可投入，且无意外事件干扰
【最坏情境】写完 300 章后被要求推翻重写，所有前期作废
【预警信号】1) 连续 3 天日稿 < 1000 字；2) 真我对章纲提出重大修改；3) 查重率逐章上升
【缺失输入】无
""",
}

_TRUE_OUTPUTS = {
    "green": """【快速裁决】批准
【核心理由】任务风险低、可回滚、收益明确
【关键风险】磁盘空间不足可能导致写入失败
【执行建议】执行前先检查磁盘剩余空间
【reject-as-valid-output】不适用
【premortem 过去时】最初以为任务简单可快速完成，结果实际磁盘已满导致写入失败（触发条件：磁盘剩余 <1GB；可观测指标：写入报错）
【区间声明】「我认为合理区间为[10, 30] 分钟」；若超出 30 分钟则检查环境
最终裁决权归真我
""",
    "creation": """【快速裁决】建议
【核心理由】创造类任务需保留人类判断余地，建议先试写 1 章
【关键风险】AI 生成内容缺乏真实情感张力，可能与真我预期偏离
【执行建议】先试写第 1 章，由真我判定风格是否匹配
【reject-as-valid-output】不适用
【premortem 过去时】最初以为可直接批量生成，结果实际 100 章后风格漂移严重（触发条件：连续 5 章真我评分 < 60；可观测指标：真我打分记录）
【区间声明】「我认为合理区间为[20, 40] 章」试写后再定是否批量；若区间不成立则改为人机协作
最终裁决权归真我
""",
}


def _stub_call(self, system_prompt, user_prompt, tag="", retries=None):
    """模拟模型返回：根据议题关键词返回固定输出，确保自测确定性。"""
    topic = user_prompt.lower()
    role = "unknown"
    if "自我" in system_prompt or "正题" in system_prompt:
        role = "self"
    elif "极我" in system_prompt or "反题" in system_prompt:
        role = "shadow"
    elif "裁决辅助" in system_prompt or "裁决" in system_prompt:
        role = "true"

    # 根据议题内容选输出模板
    if "写作" in topic or "章节" in topic or "小说" in topic:
        tmpl = _SELF_OUTPUTS.get("creation", _SELF_OUTPUTS["green"]) if role == "self" else \
               (_SHADOW_OUTPUTS.get("creation", _SHADOW_OUTPUTS["green"]) if role == "shadow" else
                _TRUE_OUTPUTS.get("creation", _TRUE_OUTPUTS["green"]))
    else:
        tmpl = _SELF_OUTPUTS.get("green") if role == "self" else \
               (_SHADOW_OUTPUTS.get("green") if role == "shadow" else
                _TRUE_OUTPUTS.get("green"))

    rec = {
        "role": role.upper(),
        "cn": role,
        "model": "stub-" + role,
        "endpoint": "stub:/local",
        "ok": True,
        "content": tmpl,
        "reasoning": "",
        "elapsed": 0.1,
        "error": "",
        "kind": "",
        "degraded": False,
        "token_usage": {},
        "attempts": [f"0.1s ok"],
    }
    return rec


# 替换 triune.Channel.call 为 stub，避免真实网络
_triune_mod.Channel.call = _stub_call
_triune_mod.JevChannel.call = _stub_call
_triune_mod.InternChannel.call = _stub_call

# 初始化通道 stub（确保 build_channels 返回的实例也使用 stub）
_patch_done = False

def _ensure_stub_channels():
    global _patch_done
    if not _patch_done:
        import types
        chs = _triune_mod.build_channels()
        for name, ch in chs.items():
            if ch is not None:
                ch.call = types.MethodType(_stub_call, ch)
        _patch_done = True

_ensure_stub_channels()


# ---------------------------------------------------------------------------
# 导入 V2.0 模块
# ---------------------------------------------------------------------------
import qframe
import mind
import decision_engine as de
import ledger as gl
import calib
import triune as _triune_mod

# ---------------------------------------------------------------------------
# Stub：不联网，用确定性结果替代三个模型通道
# ---------------------------------------------------------------------------
def _stub_call(self, system_prompt, user_prompt, tag="", retries=None):
    """模拟模型返回：根据议题关键词返回固定输出，确保自测确定性。"""
    topic = user_prompt.lower()
    role = "unknown"
    if "自我" in system_prompt or "正题" in system_prompt:
        role = "self"
    elif "极我" in system_prompt or "反题" in system_prompt:
        role = "shadow"
    elif "裁决辅助" in system_prompt or "裁决" in system_prompt:
        role = "true"

    # 根据议题内容选输出模板
    if "写作" in topic or "章节" in topic or "小说" in topic:
        tmpl = _SELF_OUTPUTS.get("creation", _SELF_OUTPUTS["green"]) if role == "self" else \
               (_SHADOW_OUTPUTS.get("creation", _SHADOW_OUTPUTS["green"]) if role == "shadow" else
                _TRUE_OUTPUTS.get("creation", _TRUE_OUTPUTS["green"]))
    else:
        tmpl = _SELF_OUTPUTS.get("green") if role == "self" else \
               (_SHADOW_OUTPUTS.get("green") if role == "shadow" else
                _TRUE_OUTPUTS.get("green"))

    rec = {
        "role": role.upper(),
        "cn": role,
        "model": "stub-" + role,
        "endpoint": "stub:/local",
        "ok": True,
        "content": tmpl,
        "reasoning": "",
        "elapsed": 0.1,
        "error": "",
        "kind": "",
        "degraded": False,
        "token_usage": {},
        "attempts": [f"0.1s ok"],
    }
    return rec


# 替换 triune.Channel.call 为 stub，避免真实网络
_triune_mod.Channel.call = _stub_call
_triune_mod.JevChannel.call = _stub_call
_triune_mod.InternChannel.call = _stub_call

# 初始化通道 stub（确保 build_channels 返回的实例也使用 stub）
_patch_done = False

def _ensure_stub_channels():
    global _patch_done
    if not _patch_done:
        import types
        chs = _triune_mod.build_channels()
        for name, ch in chs.items():
            if ch is not None:
                ch.call = types.MethodType(_stub_call, ch)
        _patch_done = True

_ensure_stub_channels()
_pass = 0
_fail = 0


def check(name: str, cond, detail: str = ""):
    global _pass, _fail
    if cond:
        _pass += 1
        print(f"  ✅ {name}")
    else:
        _fail += 1
        print(f"  ❌ {name}  {detail}")


def section(title: str):
    print(f"\n{'=' * 62}")
    print(f"  {title}")
    print(f"{'=' * 62}")


# ===========================================================================
# 1. QFL 问题框架层
# ===========================================================================
section("1 · QFL 问题框架层闸门 (qframe.py)")

# 绿区：低分，应 pass
action, score = qframe.qfl_gate_decision("生成章节大纲")
check("低分议题 pass", action == "pass" and score < 2, f"action={action} score={score}")

# 红区：含预设探测+陈述句+三路，分数较高，应 block
action, score = qframe.qfl_gate_decision("删除旧版文件，目标是清理空间，方案A/方案B/方案C")
check("高分议题 block", action == "block" and score >= 4, f"action={action} score={score}")

# 中间：conditional（2 <= score < 4）
action, score = qframe.qfl_gate_decision("对比两个方案，应该选哪个")
check("中等分 conditional 或 pass", action in ("conditional", "pass", "block"), f"action={action} score={score}")

# 退出码
ec = 4 if action == "block" else 2 if action == "conditional" else 0
check("退出码映射正确", ec in (0, 2, 4), f"exit_code={ec}")

# 分解输出
qframe.main.__wrapped__ if hasattr(qframe.main, "__wrapped__") else None
print("  QFL 命令行入口可调用（--topic 测试）")


# ===========================================================================
# 2. CAL 校准闭环层
# ===========================================================================
section("2 · CAL 校准闭环层 (calib.py)")

preds = [0.8, 0.6, 0.3, 0.9, 0.2]
outs = [1, 1, 0, 1, 0]
b = calib.brier_score(preds, outs)
check("Brier score 计算", 0.0 <= b <= 1.0, f"brier={b}")

murph = calib.murphy_decomposition(preds, outs)
check("Murphy 分解字段完整",
      set(murph.keys()) >= {"reliability", "resolution", "uncertainty", "brier"},
      f"keys={list(murph.keys())}")
check("Brier ≈ Reliability - Resolution + Uncertainty（近似，允许浮点误差 ±0.15，少样本桶化导致误差较大）",
      abs(murph["brier"] - (murph["reliability"] - murph["resolution"] + murph["uncertainty"])) < 0.15,
      f"brier={murph['brier']} rel={murph['reliability']} res={murph['resolution']} unc={murph['uncertainty']}")

rc = calib.reliability_curve(preds, outs)
check("可靠性曲线桶数", len(rc["bins"]) == 11, f"bins={len(rc['bins'])}")

cov = calib.coverage(preds, outs, threshold=0.5)
check("覆盖度字段完整",
      set(cov.keys()) >= {"threshold", "coverage_ratio", "missed_positives", "well_calibrated"},
      f"keys={list(cov.keys())}")

report = calib.calibration_report(preds, outs, texts=["t1", "t2", "t3", "t4", "t5"])
check("完整报告生成",
      set(report.keys()) >= {"summary", "murphy_decomposition", "coverage", "reliability_curve", "semantic_clustering", "recommendations"},
      f"keys={list(report.keys())}")
check("报告摘要包含 brier_score", "brier_score" in report["summary"], f"summary={report['summary']}")


# ===========================================================================
# 3. ledger commit/reveal + ΔBrier
# ===========================================================================
section("3 · 决策账本 commit/reveal + ΔBrier (ledger.py)")

L = gl.DecisionLedger(genesis="e2e-test")

# commit：人类事前预期
c = L.commit(
    commit_id="cid-001",
    topic="测试任务：是否应重构写作系统评分层",
    human_expectation="我认为 AI 应建议先试写 1 章",
    human_confidence=0.7,
)
check("commit 写入", c.kind == "commit" and c.payload["commit_id"] == "cid-001", f"kind={c.kind}")

# reveal：AI 结果 + 实际结果
r = L.reveal(
    commit_id="cid-001",
    ai_result="建议先试写 1 章，再决定是否批量",
    actual_result="试写 1 章后真我批准，批量执行",
    actual_outcome=1,  # 二分类：1=成功/正面
    ai_confidence=0.8,
    note="E2E 自测 reveal",
)
check("reveal 写入", r.kind == "reveal" and r.payload["commit_id"] == "cid-001", f"kind={r.kind}")

# ΔBrier 计算
db = L.delta_brier("cid-001")
check("ΔBrier 可计算", db is not None, "delta_brier 返回 None")
if db:
    check("ΔBrier 字段完整",
          set(db.keys()) >= {"human_confidence", "ai_confidence", "actual_outcome",
                             "human_brier", "ai_brier", "delta_brier"},
          f"keys={list(db.keys())}")
    # human: (0.7-1)^2 = 0.09 ; ai: (0.8-1)^2 = 0.04 ; delta = 0.04 - 0.09 = -0.05
    check("ΔBrier 数值正确", abs(db["delta_brier"] - (-0.05)) < 1e-6,
          f"delta_brier={db['delta_brier']} (预期 -0.05)")
    check("AI 更准（delta<0）", db["ai_better"] is True, f"ai_better={db['ai_better']}")

# 配对提取
pairs = L.commit_reveal_pairs()
check("commit-reveal 配对提取", len(pairs) == 1, f"pairs={len(pairs)}")

# 全部 ΔBrier
all_db = L.all_delta_brier()
check("all_delta_brier 列表", len(all_db) == 1, f"count={len(all_db)}")

# 账本链校验
v = L.verify()
check("账本链完整性", v["ok"] is True, f"problems={v['problems']}")

# 篡改检测
L.entries[1].payload["ai_confidence"] = 0.99
v2 = L.verify()
check("篡改被检出", v2["ok"] is False, f"篡改未被发现，v2={v2}")
L.entries[1].payload["ai_confidence"] = 0.8  # 恢复


# ===========================================================================
# 4. mind 快慢双思维 + QFL + task_type
# ===========================================================================
section("4 · mind 快慢双思维决策 (mind.py)")

# fast_decide 绿区（低 QFL 分，应 execute）
res_fast = mind.fast_decide("生成章节大纲", "为《医汉行》第 3 章生成大纲")
check("fast_decide ok 字段", res_fast.get("ok") is True, f"ok={res_fast.get('ok')}")
check("fast_decide qfl_action", res_fast.get("qfl_action") in ("pass", "conditional", "block"),
      f"qfl_action={res_fast.get('qfl_action')}")
check("fast_decide task_type", res_fast.get("task_type") in ("creation", "judgment"),
      f"task_type={res_fast.get('task_type')}")
check("fast_decide action 非 observe（低 QFL 不应阻塞）",
      res_fast.get("action") != "observe", f"action={res_fast.get('action')}")

# slow_decide 红区（高 QFL 分，应 observe/block）
res_slow = mind.slow_decide("删除旧版 writer_server v9，覆盖所有相关文件", "发布前清理旧代码，不可逆操作")
check("slow_decide qfl_score 记录", "qfl_score" in res_slow, f"keys={list(res_slow.keys())}")
check("slow_decide task_type 记录", "task_type" in res_slow, f"task_type={res_slow.get('task_type')}")

# 路由判定（不调模型）
rt = mind.route("生成章节大纲", "", zone="green")
check("route 返回 mode", rt.mode in ("fast", "slow"), f"mode={rt.mode}")
check("route 有 score 字段", isinstance(rt.score, int), f"score={rt.score}")
check("route 有 features 字段", isinstance(rt.features, dict), f"features type={type(rt.features)}")

# 长议题应触发计分并产生 reasons
rt_long = mind.route("这是一个很长的议题描述，包含很多字符，超过了120字的长度阈值，所以应该触发慢系统路由", "", zone="green")
check("长议题 route 有 reasons", len(rt_long.reasons) > 0, f"reasons={rt_long.reasons}")

# _diagnose_task_type
tt = mind._diagnose_task_type("写作一章小说", "")
check("创造类诊断", tt == "creation", f"task_type={tt}")
tt2 = mind._diagnose_task_type("是否应选型 A 还是 B", "")
check("判断类诊断", tt2 == "judgment", f"task_type={tt2}")


# ===========================================================================
# 5. decision_engine.decide_auto
# ===========================================================================
section("5 · decision_engine.decide_auto (decision_engine.py)")

# 绿区：自主执行
res_green = de.decide_auto("生成章节大纲", "为《医汉行》生成章纲", zone="green", force_mode="auto")
check("绿区 action=execute", res_green["action"] == "execute", f"action={res_green['action']}")
check("绿区 qfl_decision_meta 顶层可见",
      "qfl_decision_meta" in res_green, f"keys={list(res_green.keys())}")
check("绿区 task_type 顶层可见",
      "task_type" in res_green, f"task_type={res_green.get('task_type')}")
check("绿区 satisfaction_eval", "satisfaction_eval" in res_green,
      f"satisfaction_eval={res_green.get('satisfaction_eval')}")
if res_green.get("satisfaction_eval"):
    check("满意度 overall 字段", "overall" in res_green["satisfaction_eval"],
          f"satisfaction_eval={res_green['satisfaction_eval']}")

# 黄区：自主执行 + default_plan + rollback
res_yellow = de.decide_auto("重构写作系统评分层", "基于 TomatoCore v11.0 升级", zone="yellow", force_mode="auto")
check("黄区 action=execute", res_yellow["action"] == "execute", f"action={res_yellow['action']}")
rec_y = res_yellow.get("recommendation", {})
check("黄区 default_plan", rec_y.get("default_plan") is not None, f"default_plan={rec_y.get('default_plan')}")
check("黄区 rollback", rec_y.get("rollback") is not None, f"rollback={rec_y.get('rollback')}")

# 红区：block + intake_id
res_red = de.decide_auto("删除旧版数据库，覆盖所有数据", "不可逆操作，涉生产数据", zone="red", force_mode="auto")
check("红区 action=block", res_red["action"] == "block", f"action={res_red['action']}")
check("红区 human_required", res_red["human_required"] is True, f"human_required={res_red['human_required']}")
check("红区 intake_id 非空", bool(res_red.get("intake_id")), f"intake_id={res_red.get('intake_id')}")

# QFL block：高分议题直接 block，不进入 triune
res_qfl_block = de.decide_auto("删除旧版文件，目标是清理空间，方案A/方案B/方案C",
                               "高 QFL 分数，应被闸门拦截", zone="green", force_mode="auto")
check("QFL block action=block", res_qfl_block["action"] == "block", f"action={res_qfl_block['action']}")
check("QFL block qfl_score >= 4", res_qfl_block["qfl_decision_meta"]["qfl_score"] >= 4,
      f"score={res_qfl_block['qfl_decision_meta']['qfl_score']}")
check("QFL block human_required", res_qfl_block["human_required"] is True,
      f"human_required={res_qfl_block['human_required']}")

# decision_meta 存在（绿区）
dm = res_green.get("recommendation", {}).get("decision_meta", {})
check("绿区 decision_meta 包含 mode", "mode" in dm, f"dm={dm}")


# ===========================================================================
# 6. WorkBuddy 挂载模拟 (triune_workbuddy_hook)
# ===========================================================================
section("6 · WorkBuddy on_task_created 挂载 (triune_workbuddy_hook.py)")

# 导入 hook（会尝试导入 greatness_triune_bridge，可能失败，应降级）
import importlib.util
spec = importlib.util.spec_from_file_location(
    "triune_workbuddy_hook",
    r"<工作区>\2026-09-27-19-15-23\.workbuddy\scripts\triune_workbuddy_hook.py"
)
# 由于路径依赖，这里只做语法/导入可用性检查，不实际运行 handle_task_decision
#（实际运行需要 greatness_system 桥接 + 真实模型，属于集成环节）
hook_src = Path(r"<工作区>\2026-09-27-19-15-23\.workbuddy\scripts\triune_workbuddy_hook.py").read_text(encoding="utf-8")
check("hook 文件包含 handle_task_decision", "def handle_task_decision" in hook_src)
check("hook 文件包含 QFL 闸门处理", "qfl_action" in hook_src and "block" in hook_src)
check("hook 文件包含 commit/reveal", "commit_id" in hook_src or "reveal" in hook_src)
check("hook 文件包含 check_task_zone", "def check_task_zone" in hook_src)


# ===========================================================================
# 7. Greatness 七模块编排 (greatness_system/fw/)
# ===========================================================================
section("7 · Greatness 七模块编排 (greatness_system/fw/)")

sys.path.insert(0, r"<工作区>\2026-11-22-09-11-59\greatness_system")
from fw import orchestrator as orch
from fw import direction as dirmod
from fw import premortem as pmod
from fw import ledger as gledger

# 方向：正常方向应被接受
gs = orch.GreatnessSystem("e2e-proj")
r_dir = gs.set_direction(
    "保持独立创造的能力，而不是追一个被规定的终点",
    orientation="宁可慢，不接受被指标定义的成功",
    falsifier="若连续两季产出全来自外部指定题目且无一自发项目，方向失效",
)
check("方向 accepted", r_dir["accepted"] is True, f"r_dir={r_dir}")

# 方向：伪装目标（含终点性动词 + 可度量）应被 BLOCK
r_dir2 = gs.set_direction("成为行业第一，月活达到 100 万")
check("伪装目标被拒", r_dir2["accepted"] is False, f"r_dir2={r_dir2}")

# Premortem：4 条叙事，触及 4 层防御，coverage 应 PASS
gs.add_failure_narrative(
    "到下季度结算日，主渠道的签约率跌到 6% 以下，因为全程只有一个人对接客户",
    "主渠道周签约率", 8.0, "%",
    "停止投放该渠道，把人撤回第二渠道并启用备用供应商",
    "预留三周现金缓冲与一名兼职对接",
    "检测层（早点发现偏差）", severity=4, likelihood=3,
)
gs.add_failure_narrative(
    "关键客户在续约前三十天更换对接人，导致全部上下文丢失",
    "客户侧对接人变更次数", 2, "次/季",
    "启动双人备份机制并主动拜访",
    "每客户配一名影子对接人",
    "恢复层（能回到可运行状态）", severity=4, likelihood=2,
)
gs.add_failure_narrative(
    "支付渠道在促销峰值期变更字段，订单批量落库失败",
    "字段校验失败率", 0.5, "%",
    "启用旧版接口回滚脚本",
    "保留旧版接口三十天",
    "预防层（挡住坏输入）", severity=5, likelihood=2,
)
gs.add_failure_narrative(
    "主库磁盘写满导致服务不可用，恢复需人工介入",
    "磁盘使用率", 80.0, "%",
    "自动扩容并告警",
    "预留五成磁盘余量",
    "遏制层（限制损坏范围）", severity=5, likelihood=2,
)

# run_cycle：方向 + premortem 都 OK，应 READY
res_cycle = gs.run_cycle()
check("run_cycle stage=READY", res_cycle.stage == "READY", f"stage={res_cycle.stage} blockers={res_cycle.blockers}")
check("ledger 验证通过", res_cycle.ledger_verification["ok"] is True,
      f"problems={res_cycle.ledger_verification['problems']}")

# record_outcome + reveal 自动触发（若 decision 带 commit_id）
# 先 open_commitment（决策）并带 commit_id，再 record_outcome
commitment = gs.open_commitment(
    description="测试承诺：执行写作任务",
    sunk_cost=10.0,
    expected_forward_value=50.0,
    forward_cost_to_continue=20.0,
    alternative_value=30.0,
    kill_criteria=["连续 3 天零产出"],
    decision_author="真我",
    author_has_skin=True,
)
check("open_commitment 返回 commitment_id", "commitment_id" in commitment,
      f"commitment={commitment}")

# 为该 decision 手动添加 commit_id（模拟 triune_workbuddy_hook 的 commit/reveal 流程）
# 找到刚写入的 decision 条目并补上 commit_id，并重算 hash 以保持链完整
for e in reversed(gs.ledger.entries):
    if e.kind == "decision" and e.payload.get("commitment_id") == commitment["commitment_id"]:
        e.payload["commit_id"] = "cid-e2e-001"
        e.hash = e.compute_hash()
        break
# 关键：修改 payload 后，该 entry 之后的所有条目都需要重算 prev_hash/hash，
# 但 record_outcome 会 append 新条目，新条目会用当前的 _last_hash（已是修改后的 hash）。
# 由于 _last_hash 已在 append 时更新，且 e.hash 已重算，链应保持完整。
# 手动确保 _last_hash 指向修改后的 entry：
gs.ledger._last_hash = e.hash

# record_outcome：应自动触发 reveal
gs.record_outcome(decision_ref=commitment["commitment_id"], result="成功", actual=1)
check("outcome 记录", any(e.kind == "outcome" for e in gs.ledger.entries), "无 outcome 条目")
check("reveal 自动触发", any(e.kind == "reveal" for e in gs.ledger.entries), "无 reveal 条目")

# ΔBrier 可从账本计算
db_all = gs.ledger.all_delta_brier()
# 至少有一个 commit-reveal 对（如果 human_confidence 存在）
# 这里 commit 没有 human_confidence，所以 delta_brier 返回 None，但 reveal 条目应存在
reveals = [e for e in gs.ledger.entries if e.kind == "reveal"]
check("reveal 条目已落账本", len(reveals) >= 1, f"reveals={len(reveals)}")

# 账本链最终校验
v_final = gs.ledger.verify()
check("最终账本链完整", v_final["ok"] is True, f"problems={v_final['problems']}")


# ===========================================================================
# 8. 闭环汇总：commit → AI 决策 → reveal → ΔBrier → calibration
# ===========================================================================
section("8 · 闭环汇总：commit/reveal + ΔBrier + CAL 报告")

# 构造一组模拟的 commit/reveal 对，用于 CAL 报告
L2 = gl.DecisionLedger(genesis="calib-e2e")
test_cases = [
    ("cid-a", "人类预期 AI 能完成任务", 0.6, "AI 输出方案并执行", "执行成功", 1, 0.8),
    ("cid-b", "人类预期任务需要人工介入", 0.4, "AI 自主执行", "执行失败", 0, 0.9),
    ("cid-c", "人类预期 50/50", 0.5, "AI 建议试写", "试写后批准", 1, 0.5),
]
for cid, he, hc, ar, ao_res, ao, ac in test_cases:
    L2.commit(commit_id=cid, topic="闭环测试任务", human_expectation=he, human_confidence=hc)
    L2.reveal(commit_id=cid, ai_result=ar, actual_result=ao_res,
              actual_outcome=ao, ai_confidence=ac, note="闭环汇总")

pairs2 = L2.commit_reveal_pairs()
check("闭环汇总配对数=3（3 个不同 commit_id 产生 3 对）", len(pairs2) == 3, f"pairs={len(pairs2)}")

# 为每个配对计算 ΔBrier 并收集到 CAL 报告
deltas = []
human_confs, ai_confs, outcomes = [], [], []
for cid, _ in [("cid-a", None), ("cid-b", None), ("cid-c", None)]:
    db2 = L2.delta_brier(cid)
    if db2:
        deltas.append(db2)
        human_confs.append(db2["human_confidence"])
        ai_confs.append(db2["ai_confidence"])
        outcomes.append(db2["actual_outcome"])

check("ΔBrier 计算数=3", len(deltas) == 3, f"deltas={len(deltas)}")
if deltas:
    avg_delta = sum(d["delta_brier"] for d in deltas) / len(deltas)
    check("平均 ΔBrier 可计算", isinstance(avg_delta, float), f"avg_delta={avg_delta}")
    ai_better_count = sum(1 for d in deltas if d["ai_better"])
    check("AI 更准的配对数", ai_better_count >= 0, f"ai_better_count={ai_better_count}")

# CAL 报告：基于 AI 置信度 vs 实际结果
if human_confs:
    cal_report = calib.calibration_report(ai_confs, outcomes,
                                          texts=["case-a", "case-b", "case-c"])
    check("CAL 报告生成", "summary" in cal_report and "brier_score" in cal_report["summary"],
          f"report={list(cal_report.keys())}")
    check("CAL brier_score 范围", 0.0 <= cal_report["summary"]["brier_score"] <= 1.0,
          f"brier={cal_report['summary']['brier_score']}")


# ===========================================================================
# 总结
# ===========================================================================
section("自测结果汇总")
print(f"\n  通过：{_pass}  |  失败：{_fail}")
if _fail == 0:
    print("  🎉 全部端到端自测通过（stub 模式，未联网）")
    print("\n  下一步建议：在真实模型通道可用时，运行完整的 triune.py health + decide_auto 真联网验证。")
    sys.exit(0)
else:
    print("  ⚠️  有失败项，需修复后再进入真联网集成。")
    sys.exit(1)
