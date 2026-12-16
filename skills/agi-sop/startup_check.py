#!/usr/bin/env python3
"""
Quick startup check for AGI SOP system (/agi-sop entry point)
Delegates to the full implementation at agi-organization-training-sop.
"""
import sys
import json
import subprocess
from pathlib import Path

# 指向完整实现目录
REAL_SKILL_DIR = Path.home() / ".workbuddy" / "skills" / "agi-organization-training-sop"
REAL_CHECK = REAL_SKILL_DIR / "scripts" / "startup_check.py"

def quick_check():
    """委托给真实实现"""
    result = subprocess.run(
        [sys.executable, str(REAL_CHECK), "--quick"],
        capture_output=True, text=True, timeout=30
    )
    if result.returncode == 0:
        return json.loads(result.stdout)
    return {"error": result.stderr}

if __name__ == "__main__":
    if "--full" in sys.argv:
        result = subprocess.run(
            [sys.executable, str(REAL_CHECK), "--full"],
            capture_output=True, text=True, timeout=120
        )
        print(result.stdout[-3000:])
    else:
        print(json.dumps(quick_check(), ensure_ascii=False, indent=2))