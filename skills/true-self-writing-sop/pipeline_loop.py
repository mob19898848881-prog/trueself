# -*- coding: utf-8 -*-
"""自动写作流水线骨架 —— 节奏控制 + 候选评分 + 择优落盘 + 原子写入。

本文件是**通用骨架**，不含任何特定作品的绑定信息。
作品名、章节区间、调用命令、评分口径全部由环境变量或配置注入。

可复用的三条纪律（这些是本文件真正的价值）：
  1. **节奏控制**：60 秒窗口内调用数硬上限，超限阻塞等待，不靠"感觉"控制。
  2. **原子落盘**：先写临时文件再 replace，中途崩溃不产生半截文件。
  3. **逐章留痕**：每章的候选与裁决都落 JSONL，可回溯、可复算。

环境变量：
  WRITING_BOOK            作品标识（用于输出子目录名）
  WRITING_START_CH        起始章号（默认 1）
  WRITING_END_CH          结束章号
  WRITING_OUTPUT_DIR      正文输出根目录（默认 ./output）
  WRITING_WORKSPACE       工作区目录（候选稿所在处）
  WRITING_MAX_CALLS       窗口内最大调用数（默认 15）
  WRITING_WINDOW_SEC      限流窗口秒数（默认 60）
  WRITING_SLEEP           每章间隔秒数
  WRITING_CMD_TEMPLATE    写章命令模板，{ch} 会被替换成章号
  WRITING_PICK_CMD        择优命令模板
  WRITING_SCORE_CMD       评分命令模板

用法：
  python pipeline_loop.py --dry-run     # 只打印将要执行的命令，不真调
  python pipeline_loop.py --from 10 --to 20
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

# ── 配置（全部可由环境变量覆盖）────────────────────────────────────
BOOK = os.environ.get("WRITING_BOOK", "book")
START_CH = int(os.environ.get("WRITING_START_CH", "1"))
END_CH = int(os.environ.get("WRITING_END_CH", "10"))
OUTPUT_DIR = Path(os.environ.get("WRITING_OUTPUT_DIR", "output")) / BOOK
WORKSPACE = Path(os.environ.get("WRITING_WORKSPACE", "workspace"))
LOG_PATH = Path(os.environ.get("WRITING_LOG_PATH", "logs/pipeline.log"))
MAX_CALLS_PER_WINDOW = int(os.environ.get("WRITING_MAX_CALLS", "15"))
WINDOW_SEC = int(os.environ.get("WRITING_WINDOW_SEC", "60"))
SLEEP_BETWEEN_CH = int(os.environ.get("WRITING_SLEEP", "1"))

CMD_WRITE = os.environ.get("WRITING_CMD_TEMPLATE", "")
CMD_PICK = os.environ.get("WRITING_PICK_CMD", "")
CMD_SCORE = os.environ.get("WRITING_SCORE_CMD", "")
CHAPTERS_DIR = os.environ.get("WRITING_CHAPTERS_DIR", "04-正文")

CALLS = 0
LAST_RESET = time.time()


def throttle() -> None:
    """严格限制窗口内调用数：超限则阻塞等待到下一个窗口。

    纪律：不靠"感觉"控制速率，不自动重试。超限就等，不绕过去。
    """
    global CALLS, LAST_RESET
    if time.time() - LAST_RESET >= WINDOW_SEC:
        CALLS = 0
        LAST_RESET = time.time()
    if CALLS >= MAX_CALLS_PER_WINDOW:
        wait = WINDOW_SEC - (time.time() - LAST_RESET) + 1
        print(f"[throttle] 窗口内已 {CALLS} 次，等待 {wait:.0f}s")
        time.sleep(max(wait, 1))
        CALLS = 0
        LAST_RESET = time.time()
    CALLS += 1


def run(cmd: str, dry: bool = False) -> tuple[int, str]:
    """执行一条命令。dry 模式只打印不执行。"""
    if dry:
        print(f"[dry-run] {cmd}")
        return 0, ""
    throttle()
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=1800)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as exc:  # noqa: BLE001
        return 1, f"{type(exc).__name__}: {exc}"


def atomic_write(path: Path, content: str) -> None:
    """原子落盘：先写临时文件再 replace。

    纪律：中途崩溃不产生半截文件。批量长任务必须逐章原子落盘，
    否则循环结束才写回 = 中途崩溃全部进度丢失。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(content, encoding="utf-8")
    tmp.replace(path)


def append_jsonl(path: Path, obj: dict) -> None:
    """追加一条记录。逐条落盘，不攒在内存里等循环结束。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(obj, ensure_ascii=False) + "\n")


def write_chapter(ch: int, dry: bool = False) -> int:
    if not CMD_WRITE:
        print(f"[skip] 未配置 WRITING_CMD_TEMPLATE，跳过 ch{ch}")
        return 1
    return run(CMD_WRITE.replace("{ch}", str(ch)), dry)[0]


def score_candidate(ch: int, dry: bool = False) -> float:
    """给候选打分。默认无评分命令时返回 0.0。"""
    if not CMD_SCORE:
        return 0.0
    code, out = run(CMD_SCORE.replace("{ch}", str(ch)), dry)
    if code != 0:
        return 0.0
    try:
        return float(out.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return 0.0


def pick_and_accept(ch: int, dry: bool = False) -> bool:
    if not CMD_PICK:
        return False
    code, _ = run(CMD_PICK.replace("{ch}", str(ch)), dry)
    return code == 0


def copy_to_output(ch: int, dry: bool = False) -> bool:
    """把接受的章节复制到输出目录（原子）。"""
    src = WORKSPACE / BOOK / CHAPTERS_DIR / f"ch{ch:04d}.md"
    dst = OUTPUT_DIR / f"ch{ch:04d}.md"
    if dry:
        print(f"[dry-run] copy {src} -> {dst}")
        return True
    if not src.is_file():
        print(f"[miss] 找不到 {src}")
        return False
    atomic_write(dst, src.read_text(encoding="utf-8"))
    return True


def main() -> int:
    dry = "--dry-run" in sys.argv
    start, end = START_CH, END_CH
    if "--from" in sys.argv:
        start = int(sys.argv[sys.argv.index("--from") + 1])
    if "--to" in sys.argv:
        end = int(sys.argv[sys.argv.index("--to") + 1])

    ledger = Path(os.environ.get("WRITING_LEDGER", "logs/decisions.jsonl"))
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)

    for ch in range(start, end + 1):
        ts = time.strftime("%Y-%m-%dT%H:%M:%S")
        code = write_chapter(ch, dry)
        score = score_candidate(ch, dry)
        picked = pick_and_accept(ch, dry)
        copied = copy_to_output(ch, dry) if picked else False
        append_jsonl(ledger, {
            "ts": ts, "ch": ch, "write_code": code, "score": score,
            "picked": picked, "copied": copied, "dry": dry,
        })
        print(f"[ch{ch:04d}] write={code} score={score} picked={picked} copied={copied}")
        if ch < end and SLEEP_BETWEEN_CH:
            time.sleep(SLEEP_BETWEEN_CH)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
