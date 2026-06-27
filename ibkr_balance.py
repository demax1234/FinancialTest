#!/usr/bin/env python3
"""
Retrieve account balance from Interactive Brokers via the Client Portal REST API.

Prerequisites:
  1. Download the IBKR Client Portal Gateway from:
     https://www.interactivebrokers.com/en/trading/ib-api.php
  2. Start the gateway:  java -jar root/bin/run.sh root/conf.yaml
  3. Authenticate at:    https://localhost:5000
  4. Run this script:    python3 ibkr_balance.py
"""

import os
import sys
import json
import requests
import urllib3
from dotenv import load_dotenv

load_dotenv()

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

BASE_URL = os.getenv("IBKR_BASE_URL", "https://localhost:5000")
ACCOUNT_ID = os.getenv("IBKR_ACCOUNT_ID", "")

session = requests.Session()
session.verify = False


def check_auth() -> bool:
    try:
        resp = session.get(f"{BASE_URL}/v1/api/iserver/auth/status", timeout=5)
    except requests.exceptions.ConnectionError:
        print(
            f"\nImpossibile connettersi al Client Portal Gateway ({BASE_URL}).\n"
            "Per avviarlo sul tuo PC:\n"
            "  1. Scarica il gateway da: https://www.interactivebrokers.com/en/trading/ib-api.php\n"
            "  2. Avvialo:  java -jar root/bin/run.sh root/conf.yaml\n"
            "  3. Autenticati in browser su: https://localhost:5000\n"
            "  4. Riesegui questo script.\n"
        )
        sys.exit(1)
    if resp.status_code != 200:
        return False
    data = resp.json()
    return data.get("authenticated", False)


def reauthenticate():
    session.post(f"{BASE_URL}/v1/api/iserver/reauthenticate")


def get_accounts() -> list[str]:
    resp = session.get(f"{BASE_URL}/v1/api/iserver/accounts")
    resp.raise_for_status()
    data = resp.json()
    return data.get("accounts", [])


def get_portfolio_summary(account_id: str) -> dict:
    resp = session.get(f"{BASE_URL}/v1/api/portfolio/{account_id}/summary")
    resp.raise_for_status()
    return resp.json()


def get_ledger(account_id: str) -> dict:
    resp = session.get(f"{BASE_URL}/v1/api/portfolio/{account_id}/ledger")
    resp.raise_for_status()
    return resp.json()


def format_currency(value: float, currency: str = "USD") -> str:
    return f"{currency} {value:,.2f}"


def print_balance(account_id: str):
    print(f"\n{'=' * 50}")
    print(f"  Conto IBKR: {account_id}")
    print(f"{'=' * 50}")

    summary = get_portfolio_summary(account_id)

    fields = {
        "totalcashvalue":       "Liquidità totale",
        "netliquidation":       "Valore netto liquidazione",
        "equitywithloanvalue":  "Equity con prestito",
        "grosspositionvalue":   "Valore posizioni lorde",
        "maintmarginreq":       "Margine di mantenimento",
        "initmarginreq":        "Margine iniziale",
        "excessliquidity":      "Liquidità in eccesso",
    }

    for key, label in fields.items():
        entry = summary.get(key)
        if entry:
            amount = entry.get("amount", 0)
            currency = entry.get("currency", "USD")
            print(f"  {label:<35} {format_currency(amount, currency)}")

    print(f"\n--- Liquidità per valuta ---")
    ledger = get_ledger(account_id)
    for currency, data in ledger.items():
        cash = data.get("cashbalance", 0)
        if cash != 0:
            print(f"  {currency:<10} {cash:>15,.2f}")

    print(f"{'=' * 50}\n")


def main():
    if not check_auth():
        print("Sessione non autenticata. Tentativo di ri-autenticazione...")
        reauthenticate()
        if not check_auth():
            print(
                "Errore: autenticazione fallita.\n"
                "Apri https://localhost:5000 nel browser e accedi con le credenziali IBKR."
            )
            sys.exit(1)

    accounts = get_accounts()
    if not accounts:
        print("Nessun conto trovato.")
        sys.exit(1)

    target = ACCOUNT_ID if ACCOUNT_ID in accounts else accounts[0]

    if ACCOUNT_ID and ACCOUNT_ID not in accounts:
        print(f"Avviso: conto '{ACCOUNT_ID}' non trovato, uso '{target}'.")

    print_balance(target)


if __name__ == "__main__":
    main()
