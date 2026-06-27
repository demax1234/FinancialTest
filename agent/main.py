"""
Main orchestrator for the IBKR Portfolio Monitor Agent.
Coordinates market monitoring, AI analysis, and IBKR order instruction creation.
"""

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import anthropic

from .ibkr_orders import OrderInstructionManager
from .market_monitor import MarketMonitor
from .portfolio_analyzer import PortfolioAnalyzer
from .report_generator import ReportGenerator
from .state_manager import StateManager
from .strategy_engine import StrategyEngine


def _load_config(config_path: str = "config/config.yaml") -> dict:
    import yaml
    with open(config_path) as f:
        return yaml.safe_load(f)


def _resolve_account_profile(config: dict, account_ref: Optional[str]) -> Optional[dict]:
    """
    Return the account profile matching account_ref (alias or ID).
    Returns None when no accounts section or ref is None (single-account mode).
    """
    profiles = config.get("accounts", {}).get("profiles", [])
    if not profiles or not account_ref:
        return None
    for p in profiles:
        if p.get("id") == account_ref or p.get("alias") == account_ref:
            return p
    return None


class PortfolioMonitorAgent:
    """
    Token-efficient portfolio monitoring agent.

    Run modes:
    - daily:  Light scan. Reddit + RSS headlines → top 8 signals → haiku analysis.
              Typical: ~800 input tokens, ~400 output tokens.
    - weekly: Deep analysis. All sources + 13F + ARK + rebalance check.
              Typical: ~2500 input tokens, ~900 output tokens.
    - manual: Full analysis on demand.

    Multi-account:
    - Pass account_profile dict to target a specific IBKR account.
      Profile keys: id, alias, strategy, risk_tolerance, base_currency, enabled.
    """

    def __init__(
        self,
        config_path: str = "config/config.yaml",
        account_profile: Optional[dict] = None,
    ):
        self.config = _load_config(config_path)

        # Apply account-specific overrides
        if account_profile:
            self.account_id = account_profile.get("id") or None
            self.account_alias = account_profile.get("alias", self.account_id or "default")
            if account_profile.get("strategy"):
                self.config.setdefault("strategies", {})["active"] = account_profile["strategy"]
            if account_profile.get("risk_tolerance"):
                self.config.setdefault("portfolio", {})["risk_tolerance"] = account_profile["risk_tolerance"]
            if account_profile.get("base_currency"):
                self.config.setdefault("portfolio", {})["base_currency"] = account_profile["base_currency"]
        else:
            self.account_id = None
            self.account_alias = "default"

        self.state = StateManager(account_id=self.account_id)
        self.state.cleanup_old_entries(max_age_days=7)

        api_key = os.environ.get("ANTHROPIC_API_KEY")
        if not api_key:
            raise EnvironmentError(
                "ANTHROPIC_API_KEY environment variable not set.\n"
                "Export it: export ANTHROPIC_API_KEY=sk-ant-..."
            )
        self.anthropic = anthropic.Anthropic(api_key=api_key)

        sources_cfg = self.config.get("sources", {})
        self.monitor = MarketMonitor(sources_cfg.get("reddit", {}), self.state)
        self.portfolio = PortfolioAnalyzer(self.config)
        self.strategy = StrategyEngine(self.config, self.anthropic)
        self.orders = OrderInstructionManager(self.config)
        self.reporter = ReportGenerator(self.config)

    # ─── Public API ──────────────────────────────────────────────────────────

    def run(
        self,
        mode: str = "daily",
        portfolio_data: Optional[dict] = None,
        dry_run: bool = False,
        verbose: bool = True,
    ) -> dict:
        """
        Execute one agent run.

        Args:
            mode: "daily" | "weekly" | "manual"
            portfolio_data: pre-fetched portfolio dict (from MCP tools in Claude Code)
            dry_run: analyze only, don't create order instruction files
            verbose: print progress to stdout

        Returns:
            result dict with recommendations, instructions, report path, token usage
        """
        now = datetime.now()
        _p = self._print if verbose else lambda *a, **kw: None

        acct_label = f"Account: {self.account_alias}  |  " if self.account_alias != "default" else ""
        _p(f"\n{'='*65}")
        _p(f"  IBKR Portfolio Monitor Agent  |  {now.strftime('%Y-%m-%d %H:%M')}")
        _p(f"  {acct_label}Mode: {mode.upper()}  |  Strategy: {self.config.get('strategies',{}).get('active','?').upper()}")
        _p(f"{'='*65}")

        result: Dict[str, Any] = {
            "run_at": now.isoformat(),
            "mode": mode,
            "account_id": self.account_id,
            "account_alias": self.account_alias,
            "signals_found": 0,
            "recommendations": [],
            "instructions": [],
            "report_path": None,
            "token_usage": {"run_input": 0, "run_output": 0},
            "errors": [],
        }

        try:
            # 1. Portfolio
            _p("\n[1/5] Reading IBKR portfolio...")
            if portfolio_data:
                portfolio = portfolio_data
                _p(f"  Source: MCP data (${portfolio.get('total_value',0):,.0f} NAV)")
            else:
                portfolio = self.portfolio.get_portfolio_from_api(self.account_id)
                nav = portfolio.get("total_value", 0)
                src = portfolio.get("source", "?")
                acct_info = f" | account: {self.account_alias}" if self.account_alias != "default" else ""
                _p(f"  Source: {src}{acct_info} (${nav:,.0f} NAV, {len(portfolio.get('positions',[]))} positions)")

            portfolio_summary = self.portfolio.format_summary(portfolio)

            # 2. Market signals
            _p("\n[2/5] Fetching market signals...")
            sources = self.config.get("sources", {})

            reddit_signals = self.monitor.fetch_reddit_signals(
                sources.get("reddit", {}).get("subreddits", [])
            )
            _p(f"  Reddit: {len(reddit_signals)} relevant posts")

            rss_signals = []
            if mode in ("weekly", "manual") or not reddit_signals:
                rss_signals = self.monitor.fetch_rss_signals(sources.get("rss_feeds", {}).get("feeds", []))
                _p(f"  RSS: {len(rss_signals)} relevant articles")

            all_signals = reddit_signals + rss_signals
            result["signals_found"] = len(all_signals)
            signals_summary = self.monitor.summarize_signals(reddit_signals, rss_signals, [])

            # 3. Institutional 13F (weekly+)
            _p("\n[3/5] Checking institutional filings...")
            institutional = []
            if mode in ("weekly", "manual"):
                institutional = self.monitor.fetch_institutional_moves(
                    sources.get("institutional_investors", {}).get("track_investors", [])
                )
                _p(f"  Found {len(institutional)} recent 13F filings")
                signals_summary = self.monitor.summarize_signals(reddit_signals, rss_signals, institutional)
            else:
                _p("  Skipped (daily mode — runs weekly)")

            # 4. Rebalancing check
            _p("\n[4/5] Checking portfolio rebalancing...")
            rebalance_needs = []
            active_strategy = self.config.get("strategies", {}).get("active")
            if active_strategy == "all_weather":
                targets = (
                    self.config.get("strategies", {})
                    .get("all_weather", {})
                    .get("allocations", {})
                )
                rebalance_needs = self.portfolio.compute_sector_drift(portfolio, targets)
                if rebalance_needs:
                    _p(f"  ⚠️  {len(rebalance_needs)} asset classes need rebalancing")
                else:
                    _p("  All allocations within tolerance")
            else:
                _p("  Rebalancing check: N/A for current strategy")

            # 5. ARK trades (weekly+)
            ark_trades = []
            if mode in ("weekly", "manual") and sources.get("ark_invest", {}).get("enabled"):
                ark_trades = self.monitor.fetch_ark_trades(sources.get("ark_invest", {}))
                _p(f"\n  ARK: {len(ark_trades)} top positions loaded")

            # 6. AI Analysis
            _p("\n[5/5] Running AI analysis (claude-haiku)...")

            if not all_signals and not institutional and not rebalance_needs:
                _p("  No new signals. Skipping LLM analysis to preserve tokens.")
                result["recommendations"] = []
            else:
                analysis, in_tok, out_tok = self.strategy.analyze(
                    portfolio_summary=portfolio_summary,
                    signals_summary=signals_summary,
                    rebalance_needs=rebalance_needs,
                    ark_trades=ark_trades,
                    run_mode=mode,
                )

                result["token_usage"] = {"run_input": in_tok, "run_output": out_tok}
                self.state.record_token_usage(in_tok, out_tok)

                cost = (in_tok * 0.25 + out_tok * 1.25) / 1_000_000
                _p(f"  Tokens: {in_tok:,} in / {out_tok:,} out  (~${cost:.5f})")
                _p(f"  Market view: {analysis.get('market_view','')}")
                _p(f"  Risk level: {analysis.get('risk_level','?')}")

                raw_recs = analysis.get("recommendations", [])
                recs = self.strategy.filter_recommendations(raw_recs)
                result["recommendations"] = recs
                _p(f"  Recommendations: {len(recs)} (filtered from {len(raw_recs)})")

                # 7. Build order instructions
                if recs and not dry_run:
                    instructions = self.orders.build_instructions(recs, portfolio)
                    result["instructions"] = instructions

                    pending_path = self.orders.save_pending(instructions)
                    result["pending_orders_file"] = str(pending_path)

                    _p(self.orders.format_for_display(instructions))
                    _p(self.orders.format_mcp_commands(instructions))
                else:
                    analysis = {"recommendations": raw_recs}  # for report

                # 8. Report
                token_info = {
                    **result["token_usage"],
                    "cumulative": self.state.get_token_summary(),
                }
                report_path = self.reporter.generate(
                    portfolio=portfolio,
                    analysis=analysis,
                    signals=all_signals,
                    institutional=institutional,
                    instructions=result["instructions"],
                    token_info=token_info,
                    run_mode=mode,
                )
                result["report_path"] = str(report_path)
                _p(f"\n  Report saved → {report_path}")

        except Exception as e:
            msg = f"Agent error: {type(e).__name__}: {e}"
            result["errors"].append(msg)
            _p(f"\n  ERROR: {msg}")
            raise
        finally:
            # Mark signals as processed and save state
            for sig in all_signals if "all_signals" in dir() else []:
                self.state.mark_processed(sig["id"])
            self.state.save()

        _p(f"\n{'─'*65}")
        _p(f"  Run complete. {result['signals_found']} signals | "
           f"{len(result['recommendations'])} recommendations | "
           f"{len(result['instructions'])} instructions pending")
        _p(f"  Cumulative cost: {self.state.get_token_summary()}")
        _p(f"{'='*65}\n")

        return result

    # ─── Multi-account orchestration ─────────────────────────────────────────

    @classmethod
    def run_all_accounts(
        cls,
        config_path: str = "config/config.yaml",
        mode: str = "daily",
        dry_run: bool = False,
        verbose: bool = True,
    ) -> List[dict]:
        """
        Run the agent for every enabled account profile defined in config.

        Returns:
            List of per-account result dicts (same structure as run() output).
        """
        config = _load_config(config_path)
        profiles = [
            p for p in config.get("accounts", {}).get("profiles", [])
            if p.get("enabled", True) and p.get("id")
        ]

        if not profiles:
            if verbose:
                print(
                    "[multi-account] No enabled account profiles with IDs found in config.\n"
                    "  Add account IDs under accounts.profiles in config/config.yaml."
                )
            return []

        if verbose:
            print(f"\n[multi-account] Running {len(profiles)} account(s): "
                  f"{', '.join(p.get('alias', p['id']) for p in profiles)}")

        results = []
        for profile in profiles:
            alias = profile.get("alias", profile["id"])
            if verbose:
                print(f"\n{'#'*65}")
                print(f"  Starting account: {alias} ({profile['id']})")
                print(f"{'#'*65}")
            try:
                agent = cls(config_path=config_path, account_profile=profile)
                result = agent.run(mode=mode, dry_run=dry_run, verbose=verbose)
            except Exception as exc:
                result = {
                    "account_id": profile.get("id"),
                    "account_alias": alias,
                    "mode": mode,
                    "errors": [f"{type(exc).__name__}: {exc}"],
                    "recommendations": [],
                    "instructions": [],
                }
                if verbose:
                    print(f"  [ERROR] {alias}: {exc}")
            results.append(result)

        if verbose:
            print(f"\n{'='*65}")
            print(f"  All-accounts run complete: {len(results)} account(s) processed")
            ok = sum(1 for r in results if not r.get("errors"))
            print(f"  Success: {ok} | Errors: {len(results) - ok}")
            print(f"{'='*65}\n")

        return results

    # ─── MCP mode: submit pending instructions ────────────────────────────────

    @staticmethod
    def get_pending_orders(pending_dir: str = "./data") -> List[dict]:
        """Load the most recent pending orders file."""
        files = sorted(Path(pending_dir).glob("pending_orders_*.json"), reverse=True)
        if not files:
            return []
        with open(files[0]) as f:
            return json.load(f).get("instructions", [])

    @staticmethod
    def _print(msg: str):
        print(msg, flush=True)
