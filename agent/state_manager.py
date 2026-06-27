"""Persistent state management - tracks processed items to avoid reprocessing."""

import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional


class StateManager:
    """Manages agent state on disk to avoid reprocessing already-seen content."""

    def __init__(self, state_path: str = "data/state.json", account_id: Optional[str] = None):
        if account_id:
            p = Path(state_path)
            state_path = str(p.parent / f"state_{account_id}.json")
        self.state_path = state_path
        self.account_id = account_id
        self.state = self._load()

    def _load(self) -> dict:
        try:
            with open(self.state_path) as f:
                return json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            return {
                "processed_ids": {},
                "last_run": None,
                "run_count": 0,
                "last_13f_check": None,
                "token_usage": {"total_input": 0, "total_output": 0},
            }

    def save(self):
        Path(self.state_path).parent.mkdir(parents=True, exist_ok=True)
        self.state["last_run"] = datetime.now().isoformat()
        self.state["run_count"] = self.state.get("run_count", 0) + 1
        with open(self.state_path, "w") as f:
            json.dump(self.state, f, indent=2)

    def is_processed(self, item_id: str, ttl_hours: int = 24) -> bool:
        """Return True if item was already processed within TTL."""
        processed = self.state.get("processed_ids", {})
        if item_id not in processed:
            return False
        processed_at = datetime.fromisoformat(processed[item_id])
        return datetime.now() - processed_at < timedelta(hours=ttl_hours)

    def mark_processed(self, item_id: str):
        if "processed_ids" not in self.state:
            self.state["processed_ids"] = {}
        self.state["processed_ids"][item_id] = datetime.now().isoformat()

    def mark_processed_batch(self, item_ids: list):
        for item_id in item_ids:
            self.mark_processed(item_id)

    def should_check_13f(self, interval_days: int = 7) -> bool:
        """13F filings are quarterly; check only weekly."""
        last = self.state.get("last_13f_check")
        if not last:
            return True
        return datetime.now() - datetime.fromisoformat(last) > timedelta(days=interval_days)

    def record_13f_check(self):
        self.state["last_13f_check"] = datetime.now().isoformat()

    def record_token_usage(self, input_tokens: int, output_tokens: int):
        usage = self.state.setdefault("token_usage", {"total_input": 0, "total_output": 0})
        usage["total_input"] = usage.get("total_input", 0) + input_tokens
        usage["total_output"] = usage.get("total_output", 0) + output_tokens

    def get_token_summary(self) -> str:
        usage = self.state.get("token_usage", {})
        total_in = usage.get("total_input", 0)
        total_out = usage.get("total_output", 0)
        # Haiku pricing: $0.25/1M input, $1.25/1M output
        cost = (total_in * 0.25 + total_out * 1.25) / 1_000_000
        return f"Cumulative: {total_in:,} in / {total_out:,} out tokens (~${cost:.4f})"

    def get(self, key: str, default: Any = None) -> Any:
        return self.state.get(key, default)

    def set(self, key: str, value: Any):
        self.state[key] = value

    def cleanup_old_entries(self, max_age_days: int = 7):
        """Remove entries older than max_age_days to keep state file small."""
        cutoff = datetime.now() - timedelta(days=max_age_days)
        processed = self.state.get("processed_ids", {})
        self.state["processed_ids"] = {
            k: v for k, v in processed.items()
            if datetime.fromisoformat(v) > cutoff
        }
