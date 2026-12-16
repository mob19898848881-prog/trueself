#!/usr/bin/env python3
"""
WorkBuddy 启动/对话开始时的快速自检脚本
用法：python startup_check.py [--quick|--full]
"""
import sys
import json
import os
import subprocess
from pathlib import Path

SKILL_DIR = Path(__file__).parent.parent
LEDGER_DIR = SKILL_DIR / "ledger"

def quick_check():
    """快速检查：< 1秒，适合每次对话开始"""
    checks = {}
    checks["ledger_exists"] = LEDGER_DIR.exists()
    checks["reputation_json"] = (LEDGER_DIR / "reputation.json").exists()
    checks["assessments_json"] = (LEDGER_DIR / "assessments.json").exists()
    checks["daily_log"] = (LEDGER_DIR / "daily_log.md").exists()
    checks["reflections_json"] = (LEDGER_DIR / "reflections.json").exists()
    
    # 读取声誉系统状态
    if checks["reputation_json"]:
        with open(LEDGER_DIR / "reputation.json", encoding='utf-8') as f:
            rep = json.load(f)
            checks["agent_count"] = len(rep.get("agents", {}))
            checks["last_decay"] = rep.get("last_decay", "never")
    
    return checks

def full_check():
    """完整检查：运行 validate_sop.py"""
    result = subprocess.run(
        [sys.executable, "validate_sop.py"],
        cwd=SKILL_DIR / "scripts",
        capture_output=True, text=True, timeout=60
    )
    return {
        "exit_code": result.returncode,
        "stdout": result.stdout[-2000:],  # 只保留尾部
        "stderr": result.stderr[-1000:]
    }

if __name__ == "__main__":
    mode = "--full" if "--full" in sys.argv else "--quick"
    if mode == "--quick":
        print(json.dumps(quick_check(), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(full_check(), ensure_ascii=False, indent=2))