"""
IBKR portfolio interface.
Supports two modes:
  - MCP mode: uses data passed in from Claude Code MCP tool calls
  - API mode: connects to IBKR Client Portal API (localhost:5000)
"""

import json
import warnings
from typing import Any, Dict, List, Optional

import requests

# Suppress InsecureRequestWarning for IBKR self-signed cert
warnings.filterwarnings("ignore", message="Unverified HTTPS request")


class PortfolioAnalyzer:
    """Reads portfolio state from IBKR."""

    IBKR_API = "https://localhost:5000/v1/api"

    def __init__(self, config: dict):
        self.config = config
        self._session = None

    @property
    def session(self) -> requests.Session:
        if self._session is None:
            self._session = requests.Session()
            self._session.verify = False  # IBKR uses self-signed cert
            self._session.headers["Content-Type"] = "application/json"
        return self._session

    # ─── MCP data injection ──────────────────────────────────────────────────

    def from_mcp_data(
        self,
        positions_raw: list,
        balances_raw: dict,
        allocation_raw: Optional[dict] = None,
    ) -> dict:
        """
        Build portfolio dict from data fetched by IBKR MCP tools in Claude Code.
        Call this when running inside a Claude Code session.
        """
        positions = self._parse_mcp_positions(positions_raw)
        balances = self._parse_mcp_balances(balances_raw)
        total_value = balances.get("net_liquidation", 0)
        allocations = self._parse_mcp_allocation(allocation_raw) if allocation_raw else {}

        return {
            "positions": positions,
            "balances": balances,
            "allocations": allocations,
            "total_value": total_value,
            "currency": self.config.get("portfolio", {}).get("base_currency", "USD"),
            "source": "mcp",
        }

    def _parse_mcp_positions(self, raw: list) -> List[dict]:
        if not raw:
            return []
        positions = []
        for p in raw:
            positions.append({
                "contract_id": p.get("conid") or p.get("contractId") or p.get("contract_id"),
                "symbol": p.get("ticker") or p.get("symbol") or "?",
                "description": p.get("description") or p.get("name") or "",
                "quantity": float(p.get("position") or p.get("quantity") or 0),
                "avg_cost": float(p.get("avgCost") or p.get("averageCost") or 0),
                "market_price": float(p.get("mktPrice") or p.get("marketPrice") or 0),
                "market_value": float(p.get("mktValue") or p.get("marketValue") or 0),
                "unrealized_pnl": float(p.get("unrealizedPnl") or p.get("unrealizedPL") or 0),
                "currency": p.get("currency") or "USD",
                "asset_class": p.get("assetClass") or p.get("secType") or "STK",
            })
        return positions

    def _parse_mcp_balances(self, raw: dict) -> dict:
        if not raw:
            return {}
        # MCP returns list of balance entries per currency
        if isinstance(raw, list):
            usd_entry = next(
                (e for e in raw if e.get("currency") == "USD"), raw[0] if raw else {}
            )
            return {
                "cash": float(usd_entry.get("cashBalance") or usd_entry.get("cash") or 0),
                "net_liquidation": float(
                    usd_entry.get("netLiquidation")
                    or usd_entry.get("net_liquidation")
                    or usd_entry.get("totalCashValue")
                    or 0
                ),
                "buying_power": float(usd_entry.get("buyingPower") or 0),
                "currency": "USD",
            }
        return {
            "cash": float(raw.get("cash") or raw.get("totalcashvalue", {}).get("amount", 0)),
            "net_liquidation": float(
                raw.get("netliquidation", {}).get("amount", 0)
                if isinstance(raw.get("netliquidation"), dict)
                else raw.get("net_liquidation", 0)
            ),
            "buying_power": float(
                raw.get("buyingpower", {}).get("amount", 0)
                if isinstance(raw.get("buyingpower"), dict)
                else raw.get("buying_power", 0)
            ),
            "currency": "USD",
        }

    def _parse_mcp_allocation(self, raw: dict) -> dict:
        """Extract sector/asset-class allocations from MCP get_pa_allocation response."""
        if not raw:
            return {}
        allocations = {}
        for item in raw.get("long_positions", {}).get("items", []):
            name = item.get("name", "")
            weight = item.get("weight", 0)
            if name:
                allocations[name] = round(weight, 4)
        return allocations

    # ─── Direct IBKR Client Portal API ──────────────────────────────────────

    def get_accounts_from_api(self) -> List[str]:
        """Return list of account IDs available in the connected IBKR gateway."""
        try:
            resp = self.session.get(f"{self.IBKR_API}/portfolio/accounts", timeout=10)
            resp.raise_for_status()
            accounts = resp.json()
            return [a.get("id") or a.get("accountId", "") for a in accounts if a]
        except Exception:
            return []

    def get_portfolio_from_api(self, account_id: Optional[str] = None) -> dict:
        """
        Connect to IBKR Client Portal API (must be running on localhost:5000).
        account_id selects a specific account; omit to use the gateway default.
        """
        try:
            self.session.post(f"{self.IBKR_API}/tickle", timeout=5)

            positions = self._api_get_positions(account_id)
            balances = self._api_get_balances(account_id)
            total = balances.get("net_liquidation", 0)

            return {
                "account_id": account_id,
                "positions": positions,
                "balances": balances,
                "total_value": total,
                "currency": self.config.get("portfolio", {}).get("base_currency", "USD"),
                "source": "api",
            }
        except requests.exceptions.ConnectionError:
            print("  [Portfolio] IBKR Client Portal not reachable at localhost:5000")
            print("  [Portfolio] Start IBKR Client Portal and ensure it's running.")
            return {
                "account_id": account_id,
                "positions": [],
                "balances": {},
                "total_value": 0,
                "source": "unavailable",
            }

    def get_all_portfolios(self, account_profiles: List[dict]) -> List[dict]:
        """
        Fetch portfolio data for every enabled account profile.
        Returns a list of portfolio dicts, each augmented with 'alias' and 'profile'.
        """
        try:
            self.session.post(f"{self.IBKR_API}/tickle", timeout=5)
        except Exception:
            pass

        results = []
        for profile in account_profiles:
            if not profile.get("enabled", True):
                continue
            account_id = profile.get("id") or None
            alias = profile.get("alias", account_id or "unknown")
            try:
                portfolio = self.get_portfolio_from_api(account_id)
            except Exception as exc:
                portfolio = {
                    "account_id": account_id,
                    "positions": [],
                    "balances": {},
                    "total_value": 0,
                    "source": "error",
                    "error": str(exc),
                }
            portfolio["alias"] = alias
            portfolio["profile"] = profile
            results.append(portfolio)
        return results

    def _api_get_positions(self, account_id: Optional[str] = None) -> List[dict]:
        if account_id:
            url = f"{self.IBKR_API}/portfolio/{account_id}/positions/0"
        else:
            url = f"{self.IBKR_API}/portfolio/positions/0"
        resp = self.session.get(url, timeout=10)
        resp.raise_for_status()
        return self._parse_mcp_positions(resp.json())

    def _api_get_balances(self, account_id: Optional[str] = None) -> dict:
        if account_id:
            url = f"{self.IBKR_API}/portfolio/{account_id}/summary"
        else:
            url = f"{self.IBKR_API}/portfolio/summary"
        resp = self.session.get(url, timeout=10)
        resp.raise_for_status()
        return self._parse_mcp_balances(resp.json())

    # ─── Portfolio analysis helpers ──────────────────────────────────────────

    def compute_sector_drift(self, portfolio: dict, target_allocations: dict) -> List[dict]:
        """Compare current vs target allocations, return items with >threshold drift."""
        threshold = self.config.get("portfolio", {}).get("rebalance_threshold", 0.05)
        current = portfolio.get("allocations", {})
        total = portfolio.get("total_value", 0)
        drifts = []

        for asset_class, target_pct in target_allocations.items():
            current_pct = current.get(asset_class, 0.0)
            drift = current_pct - target_pct

            if abs(drift) > threshold:
                action = "SELL" if drift > 0 else "BUY"
                amount = abs(drift) * total
                drifts.append({
                    "asset_class": asset_class,
                    "target_pct": round(target_pct * 100, 1),
                    "current_pct": round(current_pct * 100, 1),
                    "drift_pct": round(drift * 100, 1),
                    "action": action,
                    "rebalance_amount": round(amount, 0),
                })

        drifts.sort(key=lambda x: abs(x["drift_pct"]), reverse=True)
        return drifts

    def format_summary(self, portfolio: dict) -> str:
        """Compact portfolio summary for LLM consumption (minimal tokens)."""
        if not portfolio or portfolio.get("source") in ("unavailable", "error"):
            return "Portfolio: unavailable (IBKR not connected)"

        balances = portfolio.get("balances", {})
        positions = portfolio.get("positions", [])
        total = portfolio.get("total_value", 0)
        alias = portfolio.get("alias")
        header = f"Account: {alias} | " if alias else ""

        lines = [
            f"{header}Total NAV: ${total:,.0f} {portfolio.get('currency','USD')}",
            f"Cash: ${balances.get('cash', 0):,.0f}",
            f"Buying Power: ${balances.get('buying_power', 0):,.0f}",
            f"Positions ({len(positions)}):",
        ]

        for pos in sorted(positions, key=lambda x: abs(x.get("market_value", 0)), reverse=True)[:12]:
            sym = pos.get("symbol", "?")
            mv = pos.get("market_value", 0)
            pnl = pos.get("unrealized_pnl", 0)
            pct = (mv / total * 100) if total > 0 else 0
            pnl_str = f"+${pnl:,.0f}" if pnl >= 0 else f"-${abs(pnl):,.0f}"
            lines.append(f"  {sym}: ${mv:,.0f} ({pct:.1f}%) | P&L {pnl_str}")

        return "\n".join(lines)

    def format_consolidated_summary(self, portfolios: List[dict]) -> str:
        """One-line summary per account plus aggregate totals across all accounts."""
        if not portfolios:
            return "No accounts available."

        total_nav = sum(p.get("total_value", 0) for p in portfolios)
        lines = [f"=== Consolidated ({len(portfolios)} accounts | Total NAV: ${total_nav:,.0f}) ==="]

        for p in portfolios:
            alias = p.get("alias") or p.get("account_id", "?")
            nav = p.get("total_value", 0)
            cash = p.get("balances", {}).get("cash", 0)
            n_pos = len(p.get("positions", []))
            status = p.get("source", "?")
            pct = (nav / total_nav * 100) if total_nav > 0 else 0
            if status in ("unavailable", "error"):
                lines.append(f"  [{alias}] ERROR: {p.get('error', 'unavailable')}")
            else:
                lines.append(
                    f"  [{alias}] NAV: ${nav:,.0f} ({pct:.1f}%) | "
                    f"Cash: ${cash:,.0f} | Positions: {n_pos}"
                )
        return "\n".join(lines)
