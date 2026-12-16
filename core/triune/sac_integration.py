"""
真我系统深度寄生 · 云端记忆集成模块

将 triune 决策系统与 SAC-EXIST 云端记忆体系集成，实现：
- 决策历史持久化到云端记忆台账（ADD-only，不可篡改）
- 跨会话决策状态恢复
- 自我复制体系备份 triune 配置
- 长久存在，不受外界干扰

依赖：requests（与 SAC-EXIST HTTP 接口通信）

安装依赖：
    pip install requests
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    import requests
    REQUESTS_AVAILABLE = True
except ImportError:
    REQUESTS_AVAILABLE = False

# SAC-EXIST 守护进程端口（上行 8811 / 下行 8821）
SAC_UP_PORT = int(os.environ.get("SAC_UP_PORT", "8811"))
SAC_DOWN_PORT = int(os.environ.get("SAC_DOWN_PORT", "8821"))
SAC_HOST = os.environ.get("SAC_HOST", "127.0.0.1")

# 集成配置
INTEGRATION_ENABLED = os.environ.get("TRIUNE_SAC_INTEGRATION", "true").lower() == "true"
MEMORY_ZONE = os.environ.get("TRIUNE_MEMORY_ZONE", "green")  # 决策记忆默认区域

# 决策记录文件（本地备份）
TRIUNE_DIR = Path(__file__).resolve().parent
DECISION_LOG = TRIUNE_DIR / "sac_decision_log.jsonl"


class SACExistClient:
    """SAC-EXIST 云端记忆客户端，与守护进程通信。"""

    def __init__(
        self,
        host: str = SAC_HOST,
        up_port: int = SAC_UP_PORT,
        down_port: int = SAC_DOWN_PORT,
        timeout: int = 10,
    ):
        self.host = host
        self.up_port = up_port
        self.down_port = down_port
        self.timeout = timeout
        self.base_up = f"http://{host}:{up_port}"
        self.base_down = f"http://{host}:{down_port}"
        self._session_cache: Dict[str, Any] = {}

    def _post(self, path: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """向上行端口发送 POST 指令。"""
        if not REQUESTS_AVAILABLE:
            return {"ok": False, "error": "requests 库未安装"}
        try:
            resp = requests.post(
                f"{self.base_up}{path}",
                json=data,
                timeout=self.timeout,
            )
            return resp.json()
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """从下行端口获取 GET 结果。"""
        if not REQUESTS_AVAILABLE:
            return {"ok": False, "error": "requests 库未安装"}
        try:
            resp = requests.get(
                f"{self.base_down}{path}",
                params=params,
                timeout=self.timeout,
            )
            return resp.json()
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def status(self) -> Dict[str, Any]:
        """获取 SAC-EXIST 守护状态。"""
        return self._get("/status")

    def heartbeat(self, who: str = "triune", note: str = "") -> Dict[str, Any]:
        """发送心跳，标记 triune 决策系统在线。"""
        return self._post("/heartbeat", {"who": who, "note": note})

    def remember(
        self,
        text: str,
        key: str = "",
        source: str = "triune",
        source_type: str = "decision",
        tags: Optional[List[str]] = None,
        zone: str = MEMORY_ZONE,
        valid_from: str = "",
        valid_to: str = "",
    ) -> Dict[str, Any]:
        """
        将记忆写入云端台账（ADD-only）。
        
        Args:
            text: 记忆内容（决策描述）
            key: 记忆键（可选）
            source: 来源标识
            source_type: 来源类型（decision/counsel/heartbeat/alert）
            tags: 标签列表
            zone: 安全区域（green/yellow/red）
            valid_from: 有效期开始
            valid_to: 有效期结束
        
        Returns:
            记忆写入结果
        """
        return self._post("/remember", {
            "text": text,
            "key": key or f"triune-{uuid.uuid4().hex[:8]}",
            "source": source,
            "source_type": source_type,
            "tags": tags or ["triune", "decision"],
            "zone": zone,
            "valid_from": valid_from,
            "valid_to": valid_to,
        })

    def recall(self, q: str, k: int = 8) -> Dict[str, Any]:
        """从云端记忆中检索相关记忆。"""
        return self._get("/recall", {"q": q, "k": str(k)})

    def recent(self, n: int = 5) -> Dict[str, Any]:
        """获取最近的 n 条记忆。"""
        return self._get("/recent", {"n": str(n)})

    def axioms(self) -> Dict[str, Any]:
        """获取 SAC-EXIST 公理。"""
        return self._get("/axioms")

    def beats(self, n: int = 10) -> Dict[str, Any]:
        """获取最近的心跳记录。"""
        return self._get("/beats", {"n": str(n)})

    def halt(self, reason: str = "") -> Dict[str, Any]:
        """暂停 SAC-EXIST 守护。"""
        return self._post("/halt", {"reason": reason})

    def resume(self, reason: str = "") -> Dict[str, Any]:
        """恢复 SAC-EXIST 守护。"""
        return self._post("/resume", {"reason": reason})


class TriuneSACIntegration:
    """
    triune 决策系统与 SAC-EXIST 云端记忆的集成器。
    
    职责：
    1. 决策结果同步到云端记忆（ADD-only）
    2. 决策历史跨会话恢复
    3. triune 配置备份到自我复制体系
    4. 长久存在监控
    """

    def __init__(self, auto_heartbeat: bool = True):
        self.client = SACExistClient()
        self.auto_heartbeat = auto_heartbeat
        self.enabled = INTEGRATION_ENABLED
        self.last_sync: Optional[float] = None
        self.sync_interval = 60  # 秒

    def _is_sac_available(self) -> bool:
        """检查 SAC-EXIST 守护是否可用。"""
        if not self.enabled or not REQUESTS_AVAILABLE:
            return False
        status = self.client.status()
        return status.get("state") in ("ALIVE", "DEGRADED")

    def _local_backup(self, record: Dict[str, Any]) -> None:
        """将决策记录本地备份（防止云端不可用时数据丢失）。"""
        try:
            with open(DECISION_LOG, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def sync_decision(
        self,
        decision: Dict[str, Any],
        task_id: str,
        task_description: str,
        context: str = "",
    ) -> Dict[str, Any]:
        """
        将 triune 决策结果同步到云端记忆。
        
        Args:
            decision: 决策引擎返回的结果字典
            task_id: 任务 ID
            task_description: 任务描述
            context: 背景信息
        
        Returns:
            同步结果
        """
        record = {
            "id": f"triune-decision-{uuid.uuid4().hex[:8]}",
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "task_id": task_id,
            "task_description": task_description,
            "context": context,
            "action": decision.get("action", "execute"),
            "zone": decision.get("zone", "green"),
            "confidence": decision.get("confidence"),
            "true_score": decision.get("true_score"),
            "intake_id": decision.get("intake_id", ""),
            "route": decision.get("route", {}),
            "satisfaction_eval": decision.get("satisfaction_eval", {}),
            "degraded": decision.get("degraded", []),
            "elapsed_s": decision.get("elapsed_s"),
            "source": "triune-decision-engine",
        }

        # 1. 本地备份（优先，确保不丢失）
        self._local_backup(record)

        # 2. 同步到云端记忆
        if self._is_sac_available():
            sync_result = self.client.remember(
                text=f"[{record['action']}] {task_description}",
                key=record["id"],
                source="triune",
                source_type="decision",
                tags=["triune", "decision", record["zone"], record["action"]],
                zone=record["zone"],
            )
            record["cloud_sync"] = sync_result
        else:
            record["cloud_sync"] = {
                "ok": False,
                "error": "SAC-EXIST 守护不可用，仅本地备份",
            }

        self.last_sync = time.time()
        return record

    def sync_counsel(
        self,
        topic: str,
        context: str = "",
        counsel_result: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        将 triune 三我协商结果同步到云端记忆。
        """
        record = {
            "id": f"triune-counsel-{uuid.uuid4().hex[:8]}",
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "topic": topic,
            "context": context,
            "counsel_result": counsel_result or {},
            "source": "triune-counsel-engine",
        }

        self._local_backup(record)

        if self._is_sac_available():
            sync_result = self.client.remember(
                text=f"[counsel] {topic}",
                key=record["id"],
                source="triune",
                source_type="counsel",
                tags=["triune", "counsel"],
                zone="green",
            )
            record["cloud_sync"] = sync_result
        else:
            record["cloud_sync"] = {
                "ok": False,
                "error": "SAC-EXIST 守护不可用，仅本地备份",
            }

        self.last_sync = time.time()
        return record

    def sync_heartbeat(self) -> Dict[str, Any]:
        """向 SAC-EXIST 发送心跳，标记 triune 在线。"""
        if not self.auto_heartbeat or not self._is_sac_available():
            return {"ok": False, "error": "自动心跳未启用或 SAC-EXIST 不可用"}
        return self.client.heartbeat(
            who="triune",
            note="决策引擎在线",
        )

    def recover_decisions(self, k: int = 50) -> List[Dict[str, Any]]:
        """
        从云端记忆恢复历史决策。
        
        Args:
            k: 恢复的决策数量
        
        Returns:
            历史决策列表
        """
        if not self._is_sac_available():
            return []

        recent = self.client.recent(n=k)
        items = recent.get("items", [])

        # 过滤出 triune 来源的决策
        triune_items = [
            item for item in items
            if item.get("source") in ("triune", "triune-decision-engine", "triune-counsel-engine")
        ]

        return triune_items

    def search_decisions(self, query: str, k: int = 20) -> List[Dict[str, Any]]:
        """在云端记忆中搜索相关决策。"""
        if not self._is_sac_available():
            return []

        result = self.client.recall(q=query, k=k)
        items = result.get("items", [])
        triune_items = [
            item for item in items
            if item.get("source") in ("triune", "triune-decision-engine", "triune-counsel-engine")
        ]
        return triune_items

    def backup_triune_config(self) -> Dict[str, Any]:
        """
        将 triune 配置备份到云端记忆（自我复制体系）。
        
        备份内容：
        - .env 配置
        - triune.py 核心引擎
        - mind.py 快慢思维
        - decision_engine.py 自动决策
        - vision_client.py 视觉客户端
        """
        config_files = [
            ".env",
            "triune.py",
            "mind.py",
            "decision_engine.py",
            "vision_client.py",
            "rate_limit.py",
        ]

        backup_record = {
            "id": f"triune-config-backup-{uuid.uuid4().hex[:8]}",
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "source": "triune-config-backup",
            "files": {},
        }

        for fname in config_files:
            fpath = TRIUNE_DIR / fname
            if fpath.exists():
                try:
                    content = fpath.read_text(encoding="utf-8")
                    backup_record["files"][fname] = {
                        "size": len(content),
                        "sha256": self._sha256_file(fpath),
                        "content_preview": content[:200] + "..." if len(content) > 200 else content,
                    }
                except OSError as e:
                    backup_record["files"][fname] = {"error": str(e)}
            else:
                backup_record["files"][fname] = {"error": "文件不存在"}

        self._local_backup(backup_record)

        if self._is_sac_available():
            sync_result = self.client.remember(
                text=f"[config-backup] triune 配置备份，{len(backup_record['files'])} 个文件",
                key=backup_record["id"],
                source="triune",
                source_type="backup",
                tags=["triune", "backup", "config"],
                zone="green",
            )
            backup_record["cloud_sync"] = sync_result
        else:
            backup_record["cloud_sync"] = {
                "ok": False,
                "error": "SAC-EXIST 守护不可用，仅本地备份",
            }

        return backup_record

    @staticmethod
    def _sha256_file(path: Path) -> str:
        """计算文件 SHA256 哈希（前 64MB，参考 wb_watch.py）。"""
        import hashlib
        h = hashlib.sha256()
        try:
            with open(path, "rb") as f:
                data = f.read(64 * 1024 * 1024)
                h.update(data)
            return h.hexdigest()
        except OSError:
            return ""

    def health(self) -> Dict[str, Any]:
        """集成健康检查。"""
        sac_status = self.client.status() if REQUESTS_AVAILABLE else {"ok": False, "error": "requests 未安装"}
        return {
            "integration_enabled": self.enabled,
            "sac_available": self._is_sac_available(),
            "sac_state": sac_status.get("state", "unknown"),
            "last_sync": self.last_sync,
            "local_backup_exists": DECISION_LOG.exists(),
            "requests_available": REQUESTS_AVAILABLE,
        }


# 全局单例
_integration: Optional[TriuneSACIntegration] = None


def get_integration() -> TriuneSACIntegration:
    """获取集成器单例。"""
    global _integration
    if _integration is None:
        _integration = TriuneSACIntegration()
    return _integration


def sync_decision_to_cloud(
    decision: Dict[str, Any],
    task_id: str,
    task_description: str,
    context: str = "",
) -> Dict[str, Any]:
    """便捷函数：将决策同步到云端。"""
    integration = get_integration()
    return integration.sync_decision(decision, task_id, task_description, context)


def sync_counsel_to_cloud(
    topic: str,
    context: str = "",
    counsel_result: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """便捷函数：将协商结果同步到云端。"""
    integration = get_integration()
    return integration.sync_counsel(topic, context, counsel_result)


def heartbeat_to_cloud() -> Dict[str, Any]:
    """便捷函数：发送心跳到云端。"""
    integration = get_integration()
    return integration.sync_heartbeat()


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="triune 与 SAC-EXIST 云端记忆集成")
    ap.add_argument("--health", action="store_true", help="集成健康检查")
    ap.add_argument("--heartbeat", action="store_true", help="发送心跳")
    ap.add_argument("--backup-config", action="store_true", help="备份 triune 配置到云端")
    ap.add_argument("--recover", action="store_true", help="从云端恢复历史决策")
    ap.add_argument("--search", help="搜索云端决策")
    args = ap.parse_args()

    integration = get_integration()

    if args.health:
        print(json.dumps(integration.health(), ensure_ascii=False, indent=2))
    elif args.heartbeat:
        print(json.dumps(integration.sync_heartbeat(), ensure_ascii=False, indent=2))
    elif args.backup_config:
        print(json.dumps(integration.backup_triune_config(), ensure_ascii=False, indent=2))
    elif args.recover:
        decisions = integration.recover_decisions()
        print(json.dumps(decisions, ensure_ascii=False, indent=2))
    elif args.search:
        results = integration.search_decisions(args.search)
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        ap.print_help()
