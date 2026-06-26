"""
IBKR order instruction manager.
Converts recommendations into pending IBKR order instructions.
Instructions are NOT live orders - the user must approve them in the IBKR platform.
"""

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


class OrderInstructionManager:
    """
    Prepares IBKR order instructions from AI recommendations.

    Flow:
      1. AI generates recommendations (symbol, action, %)
      2. This class builds instruction dicts with required IBKR fields
      3. Instructions are saved to JSON (pending_orders_YYYYMMDD.json)
      4. Claude Code reads the file and calls mcp__IBKR__create_order_instruction
      5. User sees instructions in IBKR platform and approves/rejects each one
    """

    def __init__(self, config: dict):
        self.config = config
        self.output_dir = Path(config.get("notifications", {}).get("pending_orders_dir", "./data"))
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def build_instructions(
        self,
        recommendations: List[dict],
        portfolio: dict,
        contract_map: Optional[Dict[str, int]] = None,
    ) -> List[dict]:
        """
        Build IBKR order instruction dicts from recommendations.

        Args:
            recommendations: filtered recommendation list from StrategyEngine
            portfolio: current portfolio dict
            contract_map: optional {symbol: contract_id} for MCP execution
        Returns:
            List of instruction dicts ready for saving / MCP execution
        """
        total_value = portfolio.get("total_value", 0)
        instructions = []

        for rec in recommendations:
            action = rec.get("action", "").upper()
            symbol = rec.get("symbol", "").strip().upper()
            alloc_change = abs(rec.get("allocation_change_pct", 1.0))

            if not symbol or action not in ("BUY", "SELL", "REBALANCE"):
                continue

            # Map REBALANCE to BUY/SELL based on allocation direction
            if action == "REBALANCE":
                action = "BUY" if rec.get("allocation_change_pct", 0) > 0 else "SELL"

            target_usd = total_value * (alloc_change / 100.0)
            current_price = self._get_current_price(symbol, portfolio)

            # Estimate share quantity (will be refined when price data available)
            quantity = None
            if current_price and current_price > 0:
                quantity = round(target_usd / current_price, 2)

            instruction = {
                # Identity
                "symbol": symbol,
                "side": action,  # BUY or SELL
                "order_type": "LIMIT",  # Always limit for safety
                "time_in_force": "DAY",

                # Sizing
                "target_value_usd": round(target_usd, 2),
                "allocation_change_pct": alloc_change,
                "estimated_quantity": quantity,
                "estimated_price": current_price,

                # For MCP execution
                "contract_id": (contract_map or {}).get(symbol),

                # Metadata
                "rationale": rec.get("rationale", ""),
                "strategy_basis": rec.get("strategy_basis", ""),
                "confidence": rec.get("confidence", 0),
                "urgency": rec.get("urgency", "LOW"),
                "time_horizon": rec.get("time_horizon", "weeks"),

                # Status
                "status": "PENDING_APPROVAL",
                "generated_at": datetime.now().isoformat(),
                "ibkr_instruction_id": None,  # filled after MCP call
            }
            instructions.append(instruction)

        return instructions

    def save_pending(self, instructions: List[dict]) -> Path:
        """Save pending instructions to JSON file. Returns file path."""
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = self.output_dir / f"pending_orders_{ts}.json"

        output = {
            "generated_at": datetime.now().isoformat(),
            "total_instructions": len(instructions),
            "status": "PENDING_APPROVAL",
            "warning": (
                "These are NOT live orders. Review each instruction and approve "
                "in the IBKR platform or via Claude Code."
            ),
            "instructions": instructions,
        }

        with open(path, "w") as f:
            json.dump(output, f, indent=2)

        return path

    def load_pending(self, path: Optional[Path] = None) -> List[dict]:
        """Load most recent (or specified) pending orders file."""
        if path is None:
            files = sorted(self.output_dir.glob("pending_orders_*.json"), reverse=True)
            if not files:
                return []
            path = files[0]

        with open(path) as f:
            data = json.load(f)
        return data.get("instructions", [])

    def mark_submitted(self, path: Path, symbol: str, ibkr_id: str):
        """Update instruction status after MCP submission."""
        with open(path) as f:
            data = json.load(f)

        for inst in data.get("instructions", []):
            if inst.get("symbol") == symbol and inst.get("ibkr_instruction_id") is None:
                inst["ibkr_instruction_id"] = ibkr_id
                inst["status"] = "SUBMITTED"
                inst["submitted_at"] = datetime.now().isoformat()
                break

        with open(path, "w") as f:
            json.dump(data, f, indent=2)

    def _get_current_price(self, symbol: str, portfolio: dict) -> Optional[float]:
        """Try to get current price from portfolio positions (if already held)."""
        for pos in portfolio.get("positions", []):
            if pos.get("symbol", "").upper() == symbol:
                return pos.get("market_price")
        return None

    # ─── Display helpers ─────────────────────────────────────────────────────

    def format_for_display(self, instructions: List[dict]) -> str:
        if not instructions:
            return "\nNo order instructions generated.\n"

        urgency_icon = {"HIGH": "🔴", "MEDIUM": "🟡", "LOW": "🟢"}
        lines = [
            "",
            "=" * 65,
            " PENDING IBKR ORDER INSTRUCTIONS  (Requires Your Approval)",
            "=" * 65,
        ]

        for i, inst in enumerate(instructions, 1):
            icon = urgency_icon.get(inst.get("urgency", "LOW"), "⚪")
            side = inst.get("side", "?")
            sym = inst.get("symbol", "?")
            target = inst.get("target_value_usd", 0)
            alloc = inst.get("allocation_change_pct", 0)
            conf = inst.get("confidence", 0)
            rationale = inst.get("rationale", "")
            basis = inst.get("strategy_basis", "")
            qty = inst.get("estimated_quantity")
            price = inst.get("estimated_price")
            horizon = inst.get("time_horizon", "")

            lines += [
                "",
                f" {i}. {icon}  {side} {sym}",
                f"    Amount : ${target:,.0f} ({alloc:.1f}% of portfolio)",
            ]
            if qty and price:
                lines.append(f"    Est.   : ~{qty:.2f} shares @ ~${price:.2f} (LIMIT)")
            lines += [
                f"    Basis  : {basis}",
                f"    Confidence: {conf}/10 | Horizon: {horizon}",
                f"    Reason : {rationale}",
            ]

        lines += [
            "",
            "─" * 65,
            " HOW TO APPROVE:",
            "  1. Run: python run_agent.py --submit-pending",
            "  2. Claude Code will call create_order_instruction for each",
            "  3. A deep-link URL will open in IBKR platform for approval",
            "  4. Review and submit each order in IBKR",
            "─" * 65,
            "",
        ]
        return "\n".join(lines)

    def format_mcp_commands(self, instructions: List[dict]) -> str:
        """
        Generate the MCP tool call sequence needed to submit these instructions.
        Shown to user so Claude Code can execute them interactively.
        """
        if not instructions:
            return ""

        lines = [
            "\n### MCP Execution Plan",
            "The following IBKR MCP tool calls will create these instructions:",
            "",
        ]

        for inst in instructions:
            sym = inst.get("symbol", "?")
            side = inst.get("side", "BUY")
            cid = inst.get("contract_id")
            qty = inst.get("estimated_quantity")
            price = inst.get("estimated_price")

            cid_note = f"contract_id: {cid}" if cid else f"contract_id: (search '{sym}' first)"
            qty_note = f"quantity: {qty}" if qty else "quantity: (calculate from price)"
            price_note = f"limit_price: {price}" if price else "limit_price: (fetch current + spread)"

            lines += [
                f"Step: {side} {sym}",
                f"  1. search_contracts(query='{sym}')",
                f"  2. create_order_instruction(",
                f"       {cid_note},",
                f"       side='{side}',",
                f"       order_type='LIMIT',",
                f"       {qty_note},",
                f"       {price_note},",
                f"       time_in_force='DAY')",
                "",
            ]

        return "\n".join(lines)
