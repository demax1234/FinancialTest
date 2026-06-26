"""
Claude Code Session Runner
===========================
This script is meant to be RUN BY CLAUDE CODE in a Claude Code session
where IBKR MCP tools are available.

Workflow:
  1. Claude Code calls IBKR MCP tools to fetch real portfolio data
  2. Passes that data into the Python agent
  3. Agent analyzes with market data + AI
  4. Agent creates order instruction list
  5. Claude Code submits each instruction via IBKR MCP create_order_instruction
  6. IBKR generates a deep-link URL the user approves in their platform

To use: tell Claude Code "run the portfolio monitor agent" and it will execute
this workflow using the IBKR MCP tools available in the session.

IMPORTANT: Claude Code will handle all the MCP calls. This file documents
the expected workflow and provides helper functions for the agent integration.
"""

# ── INSTRUCTIONS FOR CLAUDE CODE ─────────────────────────────────────────────
#
# When the user asks to run the portfolio monitor, do this:
#
# STEP 1: Read portfolio via IBKR MCP tools
#   positions  = mcp__Interactive_Brokers_IBKR__get_account_positions()
#   balances   = mcp__Interactive_Brokers_IBKR__get_account_balances()
#   allocation = mcp__Interactive_Brokers_IBKR__get_pa_allocation(type="ASSET_CLASS")
#
# STEP 2: Pass data to Python agent
#   from agent.portfolio_analyzer import PortfolioAnalyzer
#   from agent.main import PortfolioMonitorAgent
#
#   agent = PortfolioMonitorAgent()
#   portfolio = agent.portfolio.from_mcp_data(positions, balances, allocation)
#   result = agent.run(mode="weekly", portfolio_data=portfolio)
#
# STEP 3: Submit pending instructions via MCP
#   For each instruction in result['instructions']:
#     a. Search contract:
#        contract = mcp__Interactive_Brokers_IBKR__search_contracts(query=instruction['symbol'])
#        contract_id = contract[0]['contract_id']  # or underlying_contract_id
#
#     b. Get current price:
#        snapshot = mcp__Interactive_Brokers_IBKR__get_price_snapshot(contract_ids=[contract_id])
#        limit_price = calculate_limit_price(snapshot, instruction['side'])
#
#     c. Calculate quantity:
#        quantity = round(instruction['target_value_usd'] / limit_price, 0)
#
#     d. Create IBKR instruction:
#        result = mcp__Interactive_Brokers_IBKR__create_order_instruction(
#            contract_id=contract_id,
#            side=instruction['side'],        # 'BUY' or 'SELL'
#            order_type='LIMIT',
#            quantity=quantity,
#            limit_price=limit_price,
#            time_in_force='DAY'
#        )
#        # result contains a URL for the user to approve in IBKR platform
#
# STEP 4: Present approval URLs to user
#   Show the user a table of all created instructions with their approval URLs.
#   The user clicks each URL in their IBKR platform (web or app) to approve.
#
# ─────────────────────────────────────────────────────────────────────────────


def calculate_limit_price(snapshot: dict, side: str, spread_pct: float = 0.005) -> float:
    """
    Calculate a sensible limit price from a price snapshot.
    BUY: bid + small premium (ensure fill)
    SELL: ask - small discount (ensure fill)
    """
    bid = snapshot.get("bid") or snapshot.get("last") or snapshot.get("close") or 0
    ask = snapshot.get("ask") or bid * 1.001
    last = snapshot.get("last") or (bid + ask) / 2

    if side.upper() == "BUY":
        # Slightly above ask to improve fill probability
        return round(ask * (1 + spread_pct), 2)
    else:
        # Slightly below bid
        return round(bid * (1 - spread_pct), 2)


def summarize_approval_urls(instruction_results: list) -> str:
    """Format the approval URLs for display to the user."""
    if not instruction_results:
        return "No instructions were created."

    lines = [
        "",
        "╔══════════════════════════════════════════════════════════════╗",
        "║     IBKR ORDER INSTRUCTIONS — Awaiting Your Approval        ║",
        "╠══════════════════════════════════════════════════════════════╣",
        "",
    ]

    for i, res in enumerate(instruction_results, 1):
        sym = res.get("symbol", "?")
        side = res.get("side", "?")
        qty = res.get("quantity", "?")
        price = res.get("limit_price", "?")
        url = res.get("approval_url") or res.get("url") or "N/A"
        lines += [
            f"  {i}. {side} {qty} x {sym} @ ${price} (LIMIT)",
            f"     ▶ Approve: {url}",
            "",
        ]

    lines += [
        "  Instructions above are NOT live until you approve them",
        "  in the IBKR platform via the URLs above.",
        "╚══════════════════════════════════════════════════════════════╝",
        "",
    ]
    return "\n".join(lines)


# ── MARKET SOURCES REFERENCE ──────────────────────────────────────────────────
#
# Forums monitored (all public, no auth):
#   • r/SecurityAnalysis - Deep fundamental analysis (highest quality)
#   • r/ValueInvesting   - Buffett-style value investing discussion
#   • r/investing        - General investing community
#   • r/stocks           - Individual stock analysis
#   • r/ETFs             - ETF strategies
#   • r/dividends        - Income investing
#
# News RSS feeds:
#   • Reuters Business News
#   • MarketWatch Top Stories
#   • Yahoo Finance
#   • Seeking Alpha
#   • Barron's
#
# Institutional tracking (SEC EDGAR 13F):
#   • Warren Buffett (Berkshire)  - CIK 0001067983
#   • Bill Ackman (Pershing Sq.)  - CIK 0001336528
#   • Seth Klarman (Baupost)      - CIK 0001061219
#   • Michael Burry (Scion)       - CIK 0001649339
#   • Dan Loeb (Third Point)      - CIK 0001040273
#
# Investment strategies modeled:
#   • All Weather (Dalio): 30/40/15/7.5/7.5 risk-parity allocation
#   • Value (Buffett): quality companies at fair prices
#   • Contrarian (Burry): hated assets with strong fundamentals
#   • Momentum (Simons): statistical trend following
#
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print(__doc__)
    print("\nThis file is a reference document for Claude Code session execution.")
    print("To run the agent, tell Claude Code: 'run the portfolio monitor agent'")
