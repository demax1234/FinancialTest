"""
Market data collection module.
Fetches signals from Reddit, RSS feeds, and SEC EDGAR institutional filings.
Token-efficient: pre-filters content before sending to LLM.
"""

import hashlib
import json
import re
import time
from datetime import datetime, timedelta
from typing import List, Optional

import xml.etree.ElementTree as ET

import requests

from .state_manager import StateManager


# Financial keywords weighted by signal strength
SIGNAL_KEYWORDS = {
    # Strong directional signals
    "strong buy": 2.0, "strong sell": 2.0, "short squeeze": 1.8,
    "earnings beat": 1.6, "earnings miss": 1.6, "guidance raised": 1.6,
    "guidance cut": 1.6, "bankruptcy": 1.8, "fraud": 1.8,
    # Moderate signals
    "undervalued": 1.3, "overvalued": 1.3, "catalyst": 1.3,
    "breakout": 1.2, "support": 1.0, "resistance": 1.0,
    "bullish": 1.2, "bearish": 1.2, "rally": 1.1, "correction": 1.1,
    "recession": 1.4, "inflation": 1.3, "rate hike": 1.3, "rate cut": 1.4,
    "fed": 1.1, "fomc": 1.3, "cpi": 1.2, "gdp": 1.1,
    # Strategy keywords
    "dividend": 1.1, "buyback": 1.1, "acquisition": 1.3, "merger": 1.3,
    "ipo": 1.2, "spin-off": 1.2, "earnings": 1.1, "revenue": 1.0,
    "all weather": 1.5, "value investing": 1.3, "deep value": 1.4,
    "buy": 0.5, "sell": 0.5,  # generic - low weight
}

# Sectors of interest
RELEVANT_SECTORS = {
    "technology", "ai", "artificial intelligence", "semiconductor",
    "healthcare", "biotech", "energy", "renewable", "financial",
    "consumer", "retail", "real estate", "reit",
}


class MarketMonitor:
    """Collects and pre-filters market signals from multiple sources."""

    REDDIT_API = "https://www.reddit.com/r/{sub}/top.json"
    SEC_SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik}.json"
    SEC_EDGAR_BASE = "https://www.sec.gov/cgi-bin/browse-edgar"

    def __init__(self, config: dict, state: StateManager):
        self.config = config
        self.state = state
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "PortfolioMonitorAgent/1.0 (educational project; contact: agent@example.com)"
        })

    # ─── Reddit ──────────────────────────────────────────────────────────────

    def fetch_reddit_signals(self, subreddits: list) -> List[dict]:
        """Fetch top posts from financial subreddits, pre-filtered for relevance."""
        if not subreddits or not self.config.get("enabled", True):
            return []

        signals = []
        max_posts = self.config.get("max_posts_per_sub", 8)
        min_score = self.config.get("min_score", 150)

        for sub_conf in subreddits:
            sub = sub_conf["name"]
            weight = sub_conf.get("weight", 1.0)

            try:
                resp = self.session.get(
                    self.REDDIT_API.format(sub=sub),
                    params={"t": "day", "limit": max_posts * 2},
                    timeout=12,
                )
                if resp.status_code == 429:
                    time.sleep(2)
                    continue
                resp.raise_for_status()

                posts = resp.json().get("data", {}).get("children", [])

                for post in posts:
                    p = post.get("data", {})
                    if p.get("score", 0) < min_score:
                        continue
                    if p.get("stickied") or p.get("is_video"):
                        continue

                    post_id = p.get("id", "")
                    if self.state.is_processed(f"reddit_{post_id}"):
                        continue

                    text = p.get("title", "") + " " + p.get("selftext", "")[:300]
                    relevance = self._score_relevance(text)

                    if relevance < 0.3:
                        continue

                    tickers = self._extract_tickers(text)
                    signals.append({
                        "id": f"reddit_{post_id}",
                        "source": f"r/{sub}",
                        "title": p["title"][:120],
                        "snippet": p.get("selftext", "")[:200].strip(),
                        "tickers": tickers,
                        "score": p.get("score", 0),
                        "comments": p.get("num_comments", 0),
                        "relevance": round(relevance * weight, 2),
                        "url": f"https://reddit.com{p.get('permalink', '')}",
                        "created_at": datetime.fromtimestamp(
                            p.get("created_utc", 0)
                        ).isoformat(),
                    })

                time.sleep(0.5)  # Respectful rate limiting

            except Exception as e:
                print(f"  [Reddit] Error fetching r/{sub}: {e}")

        signals.sort(key=lambda x: x["relevance"] * min(x["score"] / 500, 3), reverse=True)
        return signals[:15]

    # ─── RSS ─────────────────────────────────────────────────────────────────

    def fetch_rss_signals(self, feeds: list) -> List[dict]:
        """Fetch and filter articles from financial RSS feeds using stdlib XML parser."""
        if not feeds or not self.config.get("enabled", True):
            return []

        signals = []

        for feed_conf in feeds:
            url = feed_conf.get("url", "")
            name = feed_conf.get("name", url)
            weight = feed_conf.get("weight", 1.0)

            try:
                resp = self.session.get(url, timeout=12)
                resp.raise_for_status()
                entries = self._parse_rss_xml(resp.text)

                for entry in entries[:10]:
                    entry_id = hashlib.md5(
                        (entry.get("link") or entry.get("title") or "").encode()
                    ).hexdigest()

                    if self.state.is_processed(f"rss_{entry_id}"):
                        continue

                    text = entry.get("title", "") + " " + entry.get("summary", "")[:300]
                    relevance = self._score_relevance(text)

                    if relevance < 0.4:
                        continue

                    tickers = self._extract_tickers(text)
                    signals.append({
                        "id": f"rss_{entry_id}",
                        "source": name,
                        "title": entry.get("title", "")[:120],
                        "snippet": entry.get("summary", "")[:200].strip(),
                        "tickers": tickers,
                        "relevance": round(relevance * weight, 2),
                        "url": entry.get("link", ""),
                        "created_at": entry.get("published", datetime.now().isoformat()),
                    })

            except Exception as e:
                print(f"  [RSS] Error fetching {name}: {e}")

        signals.sort(key=lambda x: x["relevance"], reverse=True)
        return signals[:15]

    def _parse_rss_xml(self, xml_text: str) -> List[dict]:
        """Parse RSS/Atom XML without external dependencies."""
        entries = []
        try:
            # Strip namespace declarations for simpler parsing
            xml_clean = re.sub(r' xmlns[^"]*"[^"]*"', "", xml_text)
            xml_clean = re.sub(r"<\?xml[^>]*\?>", "", xml_clean).strip()
            root = ET.fromstring(xml_clean)

            # RSS 2.0
            items = root.findall(".//item")
            # Atom
            if not items:
                items = root.findall(".//entry")

            for item in items:
                def _text(tag: str) -> str:
                    el = item.find(tag)
                    return (el.text or "").strip() if el is not None else ""

                entry = {
                    "title": _text("title"),
                    "link": _text("link") or _text("url"),
                    "summary": _text("description") or _text("summary") or _text("content"),
                    "published": _text("pubDate") or _text("published") or _text("updated"),
                }
                if entry["title"] or entry["summary"]:
                    entries.append(entry)

        except ET.ParseError as e:
            # Try a simple regex fallback for malformed XML
            titles = re.findall(r"<title[^>]*>(.*?)</title>", xml_text, re.DOTALL)
            for t in titles[1:]:  # skip feed title
                cleaned = re.sub(r"<[^>]+>", "", t).strip()
                if cleaned:
                    entries.append({"title": cleaned, "link": "", "summary": "", "published": ""})

        return entries

    # ─── SEC EDGAR 13F ───────────────────────────────────────────────────────

    def fetch_institutional_moves(self, investors: list) -> List[dict]:
        """
        Check SEC EDGAR for recent 13F filings from famous investors.
        Runs weekly (not every day) to conserve API calls.
        """
        if not investors:
            return []

        if not self.state.should_check_13f(interval_days=7):
            print("  [SEC] Skipping 13F check (checked within last 7 days)")
            return self.state.get("last_13f_data", [])

        moves = []
        for investor in investors:
            cik = str(investor["cik"]).lstrip("0").zfill(10)
            name = investor["name"]

            try:
                url = self.SEC_SUBMISSIONS.format(cik=cik)
                resp = self.session.get(url, timeout=15)
                resp.raise_for_status()

                data = resp.json()
                recent = data.get("filings", {}).get("recent", {})
                forms = recent.get("form", [])
                dates = recent.get("filingDate", [])
                accessions = recent.get("accessionNumber", [])
                descriptions = recent.get("primaryDocument", [])

                # Find most recent 13F
                for i, form in enumerate(forms):
                    if form in ("13F-HR", "13F-HR/A"):
                        filing_date = dates[i] if i < len(dates) else "Unknown"

                        # Only report if filed in last 90 days
                        try:
                            fd = datetime.strptime(filing_date, "%Y-%m-%d")
                            if datetime.now() - fd > timedelta(days=90):
                                break
                        except ValueError:
                            pass

                        moves.append({
                            "investor": name,
                            "strategy": investor.get("strategy", "unknown"),
                            "filing_type": form,
                            "date": filing_date,
                            "cik": cik,
                            "accession": accessions[i] if i < len(accessions) else "",
                        })
                        break

                time.sleep(0.3)

            except Exception as e:
                print(f"  [SEC] Error fetching data for {name}: {e}")

        self.state.record_13f_check()
        self.state.set("last_13f_data", moves)
        return moves

    # ─── ARK Invest ──────────────────────────────────────────────────────────

    def fetch_ark_trades(self, ark_config: dict) -> List[dict]:
        """
        Fetch ARK Invest daily trade disclosures.
        ARK publishes holdings CSV daily at their website.
        """
        if not ark_config or not ark_config.get("enabled", False):
            return []

        state_key = "last_ark_check"
        last_check = self.state.get(state_key)
        if last_check:
            try:
                if datetime.now() - datetime.fromisoformat(last_check) < timedelta(hours=12):
                    return self.state.get("last_ark_data", [])
            except ValueError:
                pass

        # ARK posts their holdings as a public CSV
        url = ark_config.get("url", "")
        fund = ark_config.get("fund", "ARKK")

        try:
            resp = self.session.get(url, timeout=15)
            resp.raise_for_status()

            lines = resp.text.strip().split("\n")
            if len(lines) < 2:
                return []

            header = [h.strip().lower() for h in lines[0].split(",")]
            trades = []

            for line in lines[1:21]:  # Top 20 holdings
                cols = line.split(",")
                if len(cols) < len(header):
                    continue
                row = dict(zip(header, [c.strip() for c in cols]))
                if row.get("ticker"):
                    trades.append({
                        "fund": fund,
                        "ticker": row.get("ticker", ""),
                        "company": row.get("company", ""),
                        "shares": row.get("shares", ""),
                        "weight_pct": row.get("weight (%)", row.get("weight", "")),
                        "date": row.get("date", datetime.now().strftime("%Y-%m-%d")),
                    })

            self.state.set(state_key, datetime.now().isoformat())
            self.state.set("last_ark_data", trades)
            return trades

        except Exception as e:
            print(f"  [ARK] Error fetching ARK trades: {e}")
            return []

    # ─── Helpers ─────────────────────────────────────────────────────────────

    def _score_relevance(self, text: str) -> float:
        """Score text relevance for financial signals (0-3 scale)."""
        text_lower = text.lower()
        score = 0.0

        # Weighted keyword matching
        for kw, weight in SIGNAL_KEYWORDS.items():
            if kw in text_lower:
                score += weight

        # Bonus for stock tickers ($AAPL pattern)
        tickers = re.findall(r"\$[A-Z]{1,5}\b", text)
        score += len(set(tickers)) * 0.4

        # Relevant sectors
        for sector in RELEVANT_SECTORS:
            if sector in text_lower:
                score += 0.3

        return min(score / 5.0, 3.0)

    def _extract_tickers(self, text: str) -> List[str]:
        """Extract stock tickers from text ($AAPL or ALL-CAPS 2-5 letter words)."""
        dollar_tickers = re.findall(r"\$([A-Z]{1,5})\b", text)
        # Exclude common non-ticker words
        stopwords = {"CEO", "CFO", "CTO", "IPO", "ETF", "GDP", "CPI", "FED", "SEC",
                     "USD", "EUR", "GBP", "YOY", "EPS", "PE", "PB", "ROE", "ROI",
                     "EV", "DD", "USA", "US", "AI", "IT"}
        context_tickers = re.findall(r"\b([A-Z]{2,5})\b", text)
        filtered = [t for t in context_tickers if t not in stopwords and len(t) >= 2]
        all_tickers = list(set(dollar_tickers + filtered))
        return all_tickers[:8]  # Max 8 tickers per signal

    def summarize_signals(self, reddit: list, rss: list, institutional: list) -> str:
        """
        Produce a compact text summary of all signals for LLM consumption.
        Designed to minimize token count while preserving key information.
        """
        parts = []

        if reddit:
            parts.append("=== FORUM SIGNALS (Reddit) ===")
            for s in reddit[:8]:
                tickers = " ".join(f"${t}" for t in s.get("tickers", [])[:3])
                parts.append(
                    f"[{s['source']} | score:{s.get('score',0):,}] "
                    f"{s['title']}"
                    + (f" | Tickers: {tickers}" if tickers else "")
                )

        if rss:
            parts.append("\n=== NEWS SIGNALS ===")
            for s in rss[:8]:
                tickers = " ".join(f"${t}" for t in s.get("tickers", [])[:3])
                parts.append(
                    f"[{s['source']}] {s['title']}"
                    + (f" | {tickers}" if tickers else "")
                )

        if institutional:
            parts.append("\n=== INSTITUTIONAL 13F FILINGS ===")
            for m in institutional:
                parts.append(
                    f"{m['investor']} ({m['strategy']}): filed {m['filing_type']} on {m['date']}"
                )

        return "\n".join(parts) if parts else "No new signals."
