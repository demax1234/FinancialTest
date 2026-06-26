"""Generates markdown reports summarizing each agent run."""

from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List


class ReportGenerator:
    """Writes a Markdown report for each agent run."""

    def __init__(self, config: dict):
        self.config = config
        self.report_dir = Path(config.get("notifications", {}).get("report_dir", "./reports"))
        self.report_dir.mkdir(parents=True, exist_ok=True)

    def generate(
        self,
        portfolio: dict,
        analysis: dict,
        signals: List[dict],
        institutional: List[dict],
        instructions: List[dict],
        token_info: dict,
        run_mode: str = "daily",
    ) -> Path:
        """Write full Markdown report. Returns the file path."""
        ts = datetime.now()
        fname = f"report_{ts.strftime('%Y%m%d_%H%M')}.md"
        path = self.report_dir / fname

        lines = [
            f"# Portfolio Monitor Report",
            f"**Date:** {ts.strftime('%Y-%m-%d %H:%M')}  |  **Mode:** {run_mode.upper()}",
            "",
        ]

        # Portfolio snapshot
        lines += self._section_portfolio(portfolio)
        lines += self._section_analysis(analysis)
        lines += self._section_signals(signals)
        lines += self._section_institutional(institutional)
        lines += self._section_instructions(instructions)
        lines += self._section_tokens(token_info)

        content = "\n".join(lines)
        path.write_text(content, encoding="utf-8")
        return path

    def _section_portfolio(self, portfolio: dict) -> List[str]:
        lines = ["## Portfolio Snapshot", ""]
        if not portfolio or portfolio.get("source") == "unavailable":
            lines += ["> Portfolio data unavailable (IBKR not connected)", ""]
            return lines

        total = portfolio.get("total_value", 0)
        bal = portfolio.get("balances", {})
        lines += [
            f"| Metric | Value |",
            f"|--------|-------|",
            f"| Total NAV | ${total:,.0f} |",
            f"| Cash | ${bal.get('cash', 0):,.0f} |",
            f"| Buying Power | ${bal.get('buying_power', 0):,.0f} |",
            "",
            "### Positions",
            "",
            "| Symbol | Market Value | Weight | Unrealized P&L |",
            "|--------|-------------|--------|----------------|",
        ]

        positions = sorted(
            portfolio.get("positions", []),
            key=lambda x: abs(x.get("market_value", 0)),
            reverse=True,
        )
        for pos in positions[:20]:
            sym = pos.get("symbol", "?")
            mv = pos.get("market_value", 0)
            pnl = pos.get("unrealized_pnl", 0)
            weight = (mv / total * 100) if total > 0 else 0
            pnl_str = f"+${pnl:,.0f}" if pnl >= 0 else f"-${abs(pnl):,.0f}"
            lines.append(f"| {sym} | ${mv:,.0f} | {weight:.1f}% | {pnl_str} |")

        lines.append("")
        return lines

    def _section_analysis(self, analysis: dict) -> List[str]:
        if not analysis:
            return []
        lines = [
            "## AI Analysis",
            "",
            f"**Market View:** {analysis.get('market_view', 'N/A')}",
            f"**Risk Level:** {analysis.get('risk_level', 'N/A')}",
            f"**Portfolio Health:** {analysis.get('portfolio_health', 'N/A')}",
            "",
        ]

        themes = analysis.get("key_themes", [])
        if themes:
            lines += ["**Key Themes:**", ""] + [f"- {t}" for t in themes] + [""]

        watch = analysis.get("watch_list", [])
        if watch:
            lines += [f"**Watch List:** {', '.join(watch)}", ""]

        next_rev = analysis.get("next_review", "")
        if next_rev:
            lines += [f"**Next Review:** {next_rev}", ""]

        recs = analysis.get("recommendations", [])
        if recs:
            lines += [
                "### Recommendations",
                "",
                "| # | Action | Symbol | Alloc Δ | Confidence | Urgency | Basis |",
                "|---|--------|--------|---------|------------|---------|-------|",
            ]
            for i, r in enumerate(recs, 1):
                act = r.get("action", "?")
                sym = r.get("symbol", "?")
                alloc = r.get("allocation_change_pct", 0)
                conf = r.get("confidence", 0)
                urgency = r.get("urgency", "?")
                basis = r.get("strategy_basis", "?")
                sign = "+" if act == "BUY" else "-"
                lines.append(f"| {i} | {act} | **{sym}** | {sign}{alloc:.1f}% | {conf}/10 | {urgency} | {basis} |")

            lines.append("")
            lines.append("**Rationale:**")
            lines.append("")
            for i, r in enumerate(recs, 1):
                lines.append(f"{i}. **{r.get('symbol','?')}**: {r.get('rationale','')}")
            lines.append("")

        return lines

    def _section_signals(self, signals: List[dict]) -> List[str]:
        if not signals:
            return ["## Market Signals", "", "_No new signals this run._", ""]
        lines = [
            "## Market Signals",
            f"",
            f"*{len(signals)} signals collected and filtered*",
            "",
            "| Source | Title | Relevance |",
            "|--------|-------|-----------|",
        ]
        for s in signals[:10]:
            src = s.get("source", "?")
            title = s.get("title", "")[:80]
            rel = s.get("relevance", 0)
            lines.append(f"| {src} | {title} | {rel:.1f} |")
        lines.append("")
        return lines

    def _section_institutional(self, institutional: List[dict]) -> List[str]:
        if not institutional:
            return []
        lines = [
            "## Institutional Investor Moves (13F)",
            "",
            "| Investor | Strategy | Filing | Date |",
            "|----------|----------|--------|------|",
        ]
        for m in institutional:
            lines.append(
                f"| {m['investor']} | {m['strategy']} | {m['filing_type']} | {m['date']} |"
            )
        lines.append("")
        return lines

    def _section_instructions(self, instructions: List[dict]) -> List[str]:
        if not instructions:
            return ["## IBKR Order Instructions", "", "_None generated this run._", ""]
        lines = [
            "## IBKR Order Instructions (Pending Approval)",
            "",
            "> These are NOT live orders. Approval required in IBKR platform.",
            "",
            "| # | Side | Symbol | Target $ | Confidence | Urgency |",
            "|---|------|--------|----------|------------|---------|",
        ]
        for i, inst in enumerate(instructions, 1):
            lines.append(
                f"| {i} | {inst.get('side','?')} | **{inst.get('symbol','?')}** "
                f"| ${inst.get('target_value_usd',0):,.0f} "
                f"| {inst.get('confidence',0)}/10 "
                f"| {inst.get('urgency','?')} |"
            )
        lines.append("")
        return lines

    def _section_tokens(self, token_info: dict) -> List[str]:
        in_tok = token_info.get("run_input", 0)
        out_tok = token_info.get("run_output", 0)
        cost = (in_tok * 0.25 + out_tok * 1.25) / 1_000_000
        cumulative = token_info.get("cumulative", "")
        lines = [
            "---",
            "## Token Usage",
            "",
            f"| Run | Input | Output | Est. Cost |",
            f"|-----|-------|--------|-----------|",
            f"| This run | {in_tok:,} | {out_tok:,} | ${cost:.5f} |",
            "",
        ]
        if cumulative:
            lines += [f"*Cumulative: {cumulative}*", ""]
        return lines
