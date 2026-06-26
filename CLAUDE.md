# IBKR Portfolio Monitor Agent

## What this project does
Token-efficient AI agent that monitors financial markets and manages an Interactive Brokers portfolio.
- Scrapes Reddit financial forums + financial RSS news feeds
- Tracks famous investor 13F SEC filings (Buffett, Ackman, Burry, Klarman...)
- Uses Claude Haiku (cheapest model) for AI analysis
- Creates IBKR order instructions that the user approves in their IBKR platform
- Caches processed content to avoid re-analyzing the same signals

## Running the agent

### Inside Claude Code (recommended — uses IBKR MCP tools directly)
Just say: **"run the portfolio monitor agent"** and Claude Code will:
1. Read your IBKR portfolio via MCP tools
2. Fetch market signals from forums/news
3. Analyze with AI (Haiku for efficiency)
4. Create IBKR order instructions via MCP
5. Show you approval URLs for each instruction

### As a standalone Python script
```bash
export ANTHROPIC_API_KEY=sk-ant-...
pip install -r requirements.txt

python run_agent.py              # daily light scan
python run_agent.py run --mode weekly   # deep weekly analysis
python run_agent.py status              # show token usage stats
python run_agent.py signals             # show current signals only
```

## Architecture

```
run_agent.py              ← CLI entry point
claude_code_runner.py     ← Claude Code workflow documentation
config/config.yaml        ← All configuration (sources, strategies, limits)
agent/
  main.py                 ← Orchestrator
  market_monitor.py       ← Reddit + RSS + SEC 13F fetching
  strategy_engine.py      ← AI analysis with Claude Haiku
  portfolio_analyzer.py   ← IBKR portfolio interface (MCP + API)
  ibkr_orders.py          ← Order instruction builder
  report_generator.py     ← Markdown report writer
  state_manager.py        ← Cache/dedup processed content
data/
  state.json              ← Processed item cache (auto-managed)
  pending_orders_*.json   ← Order instructions awaiting approval
reports/
  report_*.md             ← Per-run analysis reports
```

## Token efficiency design
- Uses **claude-haiku-4-5** (~$0.25/1M input tokens)
- Pre-filters all content with keyword scoring before sending to LLM
- Caches processed signals for 24 hours (no re-analysis)
- Batches all signals into a single LLM call per run
- Daily mode: ~800 input tokens / ~400 output tokens (~$0.0002 per run)
- Weekly mode: ~2500 input tokens / ~900 output tokens (~$0.0017 per run)

## Investment strategies
Configured in `config/config.yaml` → `strategies.active`:
- `all_weather` — Ray Dalio risk-parity: 30% stocks, 40% LT bonds, 15% bonds, 7.5% gold, 7.5% commodities
- `buffett` — Warren Buffett value: quality moats, low PE, high ROE
- `momentum` — Trend following: top performers from forums and price data
- `balanced` — Mixed: growth ETFs + value + bonds + alternatives

## Safety features
- All instructions are **LIMIT orders** only (never market orders)
- Orders are **pending** until explicitly approved in IBKR platform
- Minimum confidence threshold: 6/10 (configurable)
- Maximum single trade: 10% of portfolio (configurable)
- User must click approval URL in IBKR — no automatic execution

## Market sources monitored
- **Reddit**: r/SecurityAnalysis, r/ValueInvesting, r/investing, r/stocks, r/ETFs
- **RSS**: Reuters, MarketWatch, Yahoo Finance, Seeking Alpha, Barron's
- **SEC EDGAR**: 13F filings from Buffett, Ackman, Burry, Klarman, Loeb
- **ARK Invest**: Daily holdings transparency report (weekly mode)

## Environment variables
```
ANTHROPIC_API_KEY   Required. Your Anthropic API key.
IBKR_GATEWAY_URL    Optional. Default: https://localhost:5000
```
