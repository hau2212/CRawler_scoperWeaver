"""Structured JSONL telemetry logger for evaluation harnesses and progress tracking (Phase A0)."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional


class JsonlLogger:
    """Thread-safe structured JSON lines logger."""

    def __init__(self, log_path: str | Path) -> None:
        self.log_path = Path(log_path)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def log(self, event: str, role: str = "", level: str = "info", **fields: Any) -> Dict[str, Any]:
        record: Dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": level,
            "event": event,
        }
        if role:
            record["role"] = role
        if fields:
            record.update(fields)
        line = json.dumps(record, ensure_ascii=False, default=str)
        with self._lock:
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        return record

    def progress(
        self,
        role: str,
        elapsed_sec: float,
        states_visited: int,
        frontier_size: int,
        actions_executed: int,
        unique_endpoints: int,
    ) -> None:
        self.log(
            "crawl_progress",
            role=role,
            elapsed_sec=round(elapsed_sec, 2),
            states_visited=states_visited,
            frontier_size=frontier_size,
            actions_executed=actions_executed,
            unique_endpoints=unique_endpoints,
        )

    def llm_call(
        self,
        fn_name: str,
        cache_hit: bool,
        latency_ms: float,
        success: bool,
        fallback_used: bool,
        tokens_used: int = 0,
        error: Optional[str] = None,
    ) -> None:
        self.log(
            "llm_call",
            fn=fn_name,
            cache_hit=cache_hit,
            latency_ms=round(latency_ms, 2),
            success=success,
            fallback_used=fallback_used,
            tokens_used=tokens_used,
            error=error or "",
        )
