#!/usr/bin/env python3
"""
IBKR Portfolio Monitor Agent - CLI entry point.

Usage:
  python run_agent.py                          # daily light scan
  python run_agent.py --mode weekly            # deep weekly analysis
  python run_agent.py --mode manual            # full analysis now
  python run_agent.py --dry-run                # analyze only, no IBKR instructions
  python run_agent.py --submit-pending         # submit pending orders via IBKR MCP
  python run_agent.py --status                 # show agent status and token costs

Environment:
  ANTHROPIC_API_KEY   Required. Your Anthropic API key.
  IBKR_GATEWAY_URL    Optional. Default: https://localhost:5000 (Client Portal API)
"""

import argparse
import json
import os
import sys
from pathlib import Path

# Ensure we can import from project root
sys.path.insert(0, str(Path(__file__).parent))

from agent.main import PortfolioMonitorAgent
from agent.state_manager import StateManager


def cmd_run(args):
    """Run the agent in the specified mode."""
    agent = PortfolioMonitorAgent(args.config)
    result = agent.run(
        mode=args.mode,
        dry_run=args.dry_run,
        verbose=not args.quiet,
    )

    if result.get("errors"):
        print("\nErrors encountered:")
        for e in result["errors"]:
            print(f"  ! {e}")
        sys.exit(1)

    if args.json:
        print(json.dumps(result, indent=2, default=str))

    return result


def cmd_status(args):
    """Show agent status, last run, and cumulative token/cost stats."""
    state = StateManager()
    last_run = state.get("last_run") or "Never"
    run_count = state.get("run_count", 0)
    usage = state.get("token_usage", {})
    in_tok = usage.get("total_input", 0)
    out_tok = usage.get("total_output", 0)
    cost = (in_tok * 0.25 + out_tok * 1.25) / 1_000_000

    print(f"""
╔══════════════════════════════════════════════════════════════╗
║           IBKR Portfolio Monitor — Status                    ║
╠══════════════════════════════════════════════════════════════╣
  Last run    : {last_run}
  Total runs  : {run_count}
  ─────────────────────────────────────────────────────────────
  Tokens used : {in_tok:,} input  /  {out_tok:,} output
  Model       : claude-haiku-4-5  (most efficient)
  Est. cost   : ${cost:.4f}  (all-time cumulative)
  ─────────────────────────────────────────────────────────────
  Pending orders: {_count_pending_files()} file(s) in ./data/
╚══════════════════════════════════════════════════════════════╝
""")


def cmd_submit_pending(args):
    """
    Print the MCP commands needed to submit pending orders.
    When running inside Claude Code, this output is read and the MCP calls are executed.
    """
    from agent.ibkr_orders import OrderInstructionManager
    cfg = _load_config(args.config)
    manager = OrderInstructionManager(cfg)
    instructions = manager.load_pending()

    if not instructions:
        print("No pending orders found. Run the agent first.")
        return

    print(f"\nFound {len(instructions)} pending order instructions.")
    print(manager.format_for_display(instructions))
    print(manager.format_mcp_commands(instructions))
    print("\n[Claude Code will now execute these MCP calls to create IBKR instructions.]")


def cmd_show_signals(args):
    """Quick fetch of current market signals without running full analysis."""
    from agent.market_monitor import MarketMonitor
    from agent.state_manager import StateManager

    cfg = _load_config(args.config)
    state = StateManager()
    monitor = MarketMonitor(cfg.get("sources", {}).get("reddit", {}), state)
    sources = cfg.get("sources", {})

    print("\nFetching Reddit signals...")
    reddit = monitor.fetch_reddit_signals(sources.get("reddit", {}).get("subreddits", []))
    print(f"Found {len(reddit)} relevant posts:\n")
    for s in reddit[:10]:
        print(f"  [{s['source']} | {s.get('score',0):,}♥] {s['title'][:90]}")
        if s.get("tickers"):
            print(f"    Tickers: {', '.join('$'+t for t in s['tickers'][:5])}")

    print("\nFetching RSS signals...")
    rss = monitor.fetch_rss_signals(sources.get("rss_feeds", {}).get("feeds", []))
    print(f"Found {len(rss)} relevant articles:\n")
    for s in rss[:8]:
        print(f"  [{s['source']}] {s['title'][:90]}")


def _count_pending_files() -> int:
    return len(list(Path("./data").glob("pending_orders_*.json"))) if Path("./data").exists() else 0


def _load_config(config_path: str) -> dict:
    import yaml
    try:
        with open(config_path) as f:
            return yaml.safe_load(f)
    except FileNotFoundError:
        print(f"Config file not found: {config_path}")
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser(
        description="IBKR Portfolio Monitor Agent",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--config", default="config/config.yaml", help="Config file path")
    parser.add_argument("--quiet", "-q", action="store_true", help="Suppress progress output")
    parser.add_argument("--json", action="store_true", help="Output result as JSON")

    subparsers = parser.add_subparsers(dest="command")

    # run (default)
    run_p = subparsers.add_parser("run", help="Run the agent")
    run_p.add_argument(
        "--mode", choices=["daily", "weekly", "manual"], default="daily",
        help="Scan depth (daily=light, weekly=deep, manual=full)"
    )
    run_p.add_argument("--dry-run", action="store_true", help="Analyze only, no IBKR instructions")

    # status
    subparsers.add_parser("status", help="Show agent status and token usage")

    # submit-pending
    subparsers.add_parser("submit-pending", help="Show/submit pending order instructions")

    # signals
    subparsers.add_parser("signals", help="Fetch and show current market signals only")

    args = parser.parse_args()

    if args.command == "status":
        cmd_status(args)
    elif args.command == "submit-pending":
        cmd_submit_pending(args)
    elif args.command == "signals":
        cmd_show_signals(args)
    else:
        # Default: run daily
        if not hasattr(args, "mode"):
            args.mode = "daily"
        if not hasattr(args, "dry_run"):
            args.dry_run = False
        cmd_run(args)


if __name__ == "__main__":
    main()
