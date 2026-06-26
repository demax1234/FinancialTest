"""
Strategy engine: analyzes market signals against famous investor strategies,
generates token-efficient recommendations using Claude Haiku.
"""

import json
import time
from typing import Any, Dict, List, Optional, Tuple

import anthropic


# Famous investor strategy profiles used as LLM context
INVESTOR_PROFILES = {
    "buffett": """Warren Buffett (Value): Buy wonderful companies at fair prices.
Criteria: strong moat, consistent ROE>15%, low debt, honest management, hold forever.
Favors: Consumer staples, financials, simple businesses. Avoids: tech speculation, high PE.""",

    "dalio": """Ray Dalio (All Weather): Risk-parity balanced for any economic season.
Target: 30% stocks, 40% LT bonds, 15% IT bonds, 7.5% gold, 7.5% commodities.
Key: rebalance when drift >5%. Use ETFs: VTI, TLT, IEF, GLD, PDBC.""",

    "ackman": """Bill Ackman (Activist Value): Few concentrated positions in quality businesses.
Approach: buy underperforming quality companies with activist catalyst.
Favors: 8-12 core positions, companies with pricing power and brand.""",

    "klarman": """Seth Klarman (Deep Value): Absolute return, capital preservation first.
Buy at significant discount to intrinsic value. Hold cash when nothing qualifies.
Avoids market timing. Never uses leverage. 20-30% upside minimum.""",

    "burry": """Michael Burry (Contrarian): Find deep value ignored or hated by market.
Look at small/mid caps. Bet against consensus when fundamentals differ.
Focus on liquidation value, asset coverage, FCF yield.""",

    "simons": """Jim Simons (Quant Momentum): Pattern-based systematic trading.
Follow statistical edges: momentum, mean reversion, seasonal patterns.
Diversify across many small positions. Cut losses quickly.""",
}


class StrategyEngine:
    """
    Analyzes signals and generates portfolio recommendations.
    Uses Claude Haiku for cost efficiency.
    """

    def __init__(self, config: dict, client: anthropic.Anthropic):
        self.config = config
        self.client = client
        self.active_strategy = config.get("strategies", {}).get("active", "balanced")
        self.llm_config = config.get("llm", {})

    def analyze(
        self,
        portfolio_summary: str,
        signals_summary: str,
        rebalance_needs: List[dict],
        ark_trades: List[dict],
        run_mode: str = "daily",
    ) -> Tuple[dict, int, int]:
        """
        Core analysis: send signals to LLM, get structured recommendations.
        Returns (analysis_dict, input_tokens, output_tokens).
        """
        strategy_ctx = self._build_strategy_context()
        rebalance_ctx = self._format_rebalance_needs(rebalance_needs)
        ark_ctx = self._format_ark_trades(ark_trades)
        depth = "2-3" if run_mode == "daily" else "3-6"

        prompt = f"""You are a disciplined portfolio manager. Analyze the signals below and suggest portfolio changes.

## Current Portfolio
{portfolio_summary}

## Active Strategy: {self.active_strategy.upper()}
{strategy_ctx}

## Rebalancing Needs
{rebalance_ctx}

## Market Signals (last 24h)
{signals_summary}

## ARK Invest Current Positions
{ark_ctx}

## Task
Generate {depth} specific, actionable portfolio recommendations.
Be conservative. Prioritize capital preservation. Only HIGH-confidence moves.
Always suggest LIMIT orders. Max 10% of portfolio per trade.

Reply in this exact JSON format (no markdown):
{{
  "market_view": "one sentence",
  "risk_level": "LOW|MEDIUM|HIGH",
  "key_themes": ["theme1", "theme2"],
  "recommendations": [
    {{
      "action": "BUY|SELL|HOLD|REBALANCE",
      "symbol": "TICKER",
      "allocation_change_pct": 3.0,
      "order_type": "LIMIT",
      "rationale": "max 2 sentences",
      "strategy_basis": "which investor/strategy",
      "confidence": 7,
      "urgency": "LOW|MEDIUM|HIGH",
      "time_horizon": "days|weeks|months|years"
    }}
  ],
  "portfolio_health": "GOOD|FAIR|POOR",
  "watch_list": ["TICK1", "TICK2"],
  "next_review": "suggested review timing"
}}"""

        try:
            model = self.llm_config.get("model", "claude-haiku-4-5-20251001")
            max_tokens = self.llm_config.get("max_tokens", 1500)
            temperature = self.llm_config.get("temperature", 0.2)

            response = self.client.messages.create(
                model=model,
                max_tokens=max_tokens,
                temperature=temperature,
                messages=[{"role": "user", "content": prompt}],
            )

            in_tokens = response.usage.input_tokens
            out_tokens = response.usage.output_tokens
            content = response.content[0].text.strip()

            # Parse JSON response
            start = content.find("{")
            end = content.rfind("}") + 1
            if start >= 0 and end > start:
                analysis = json.loads(content[start:end])
            else:
                analysis = {"recommendations": [], "market_view": content[:200]}

            return analysis, in_tokens, out_tokens

        except json.JSONDecodeError as e:
            print(f"  [Strategy] JSON parse error: {e}")
            return {"recommendations": [], "market_view": "Parse error"}, 0, 0
        except anthropic.APIError as e:
            print(f"  [Strategy] Anthropic API error: {e}")
            return {"recommendations": [], "market_view": f"API error: {e}"}, 0, 0

    # ─── Context builders (token-minimized) ──────────────────────────────────

    def _build_strategy_context(self) -> str:
        strategies_cfg = self.config.get("strategies", {})

        if self.active_strategy == "all_weather":
            allocs = strategies_cfg.get("all_weather", {}).get("allocations", {})
            alloc_str = ", ".join(f"{k}: {v*100:.0f}%" for k, v in allocs.items())
            return f"{INVESTOR_PROFILES['dalio']}\nTarget: {alloc_str}"

        if self.active_strategy == "buffett":
            profile = INVESTOR_PROFILES["buffett"]
            watch = strategies_cfg.get("buffett", {}).get("watch_list", [])
            return profile + (f"\nWatch list: {', '.join(watch)}" if watch else "")

        if self.active_strategy == "momentum":
            return INVESTOR_PROFILES["simons"]

        if self.active_strategy == "balanced":
            return (
                "Balanced multi-factor approach:\n"
                "- 30-40% growth ETFs (QQQ, VGT, ARKK)\n"
                "- 20-25% value ETFs (VTV, SCHD)\n"
                "- 15-20% bonds (BND, TLT)\n"
                "- 10% international (VXUS)\n"
                "- 5-10% alternatives (GLD, BTC-USD)\n"
                "Rebalance quarterly or on 5%+ drift."
            )

        # Custom: use all profiles as context
        return "\n".join(f"• {v.split(chr(10))[0]}" for v in INVESTOR_PROFILES.values())

    def _format_rebalance_needs(self, needs: List[dict]) -> str:
        if not needs:
            return "No rebalancing required."
        lines = []
        for n in needs:
            lines.append(
                f"  {n['action']} {n['asset_class']}: "
                f"current {n['current_pct']}% → target {n['target_pct']}% "
                f"(drift {n['drift_pct']:+.1f}%, ~${n['rebalance_amount']:,.0f})"
            )
        return "\n".join(lines)

    def _format_ark_trades(self, trades: List[dict]) -> str:
        if not trades:
            return "Not available."
        lines = []
        for t in trades[:8]:
            lines.append(
                f"  {t.get('ticker','?')} ({t.get('company','')}): "
                f"weight {t.get('weight_pct','?')}%"
            )
        return "\n".join(lines)

    def filter_recommendations(self, recommendations: List[dict]) -> List[dict]:
        """Apply safety filters: min confidence, max allocation, valid actions."""
        min_conf = self.config.get("portfolio", {}).get("min_confidence", 6)
        max_alloc = self.config.get("portfolio", {}).get("max_single_trade_pct", 10) * 100

        filtered = []
        for rec in recommendations:
            action = rec.get("action", "").upper()
            if action not in ("BUY", "SELL", "REBALANCE"):
                continue
            if rec.get("confidence", 0) < min_conf:
                continue
            alloc = abs(rec.get("allocation_change_pct", 0))
            if alloc > max_alloc:
                rec["allocation_change_pct"] = max_alloc * (1 if alloc > 0 else -1)
                rec["rationale"] += f" [capped at {max_alloc:.0f}%]"
            filtered.append(rec)

        return filtered
