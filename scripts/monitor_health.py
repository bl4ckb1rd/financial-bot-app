#!/usr/bin/env python3
"""Automated Health & Telemetry Monitor for Antigravity Quant Trading Bot."""

import json
import os
import sys
import urllib.error
import urllib.request
from datetime import UTC, datetime

BASE_URL = os.environ.get("BOT_BASE_URL", "http://localhost:8000").rstrip("/")


def fetch_json(endpoint: str) -> dict | list | None:
    """Fetch and decode JSON from the bot's REST API."""
    url = f"{BASE_URL}{endpoint}"
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "BotHealthMonitor/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            if resp.status == 200:
                return json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        print(f"[ERROR] Failed to query {url}: {exc}")
        return None
    return None


def run_diagnostics() -> int:
    """Evaluate trading bot telemetry and flag operational issues."""
    now_str = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    print(f"=== Antigravity Bot Health Check: {now_str} ===")
    print(f"Target: {BASE_URL}")

    # 1. Bot State Check
    state = fetch_json("/api/v1/bot/status")
    if not state or not isinstance(state, dict):
        print("[CRITICAL] Bot status endpoint unreachable or invalid payload!")
        return 1

    is_running = state.get("is_running", False)
    dry_run = state.get("dry_run", True)
    equity = state.get("total_equity_usd", "0.00")
    orders_count = state.get("open_orders_count", 0)
    pnl = state.get("realized_pnl", "0.00")
    roi = state.get("roi_pct", "0.00")
    active_symbols = state.get("active_symbols", [])

    print(
        f"Status: {'RUNNING' if is_running else 'STOPPED'} | "
        f"Mode: {'DRY RUN' if dry_run else 'REAL'} | "
        f"Equity: ${equity} | Realized PnL: ${pnl} | ROI: {roi}%"
    )
    pairs_str = ", ".join(active_symbols) if active_symbols else "None"
    print(f"Open Orders: {orders_count} | Active Pairs: {pairs_str}")

    # 2. Sentiment Check
    sentiment_data = fetch_json("/api/v1/sentiment")
    risk_level = "UNKNOWN"
    sentiment = "UNKNOWN"
    if sentiment_data and isinstance(sentiment_data, dict):
        sentiment = sentiment_data.get("sentiment", "UNKNOWN")
        risk_level = sentiment_data.get("risk_level", "UNKNOWN")
        reasoning = sentiment_data.get("reasoning", "")
        print(
            f"Sentiment: {sentiment} | Risk Level: {risk_level} | "
            f"Reasoning: {reasoning}"
        )

    # 3. Anomaly Detection
    issues: list[str] = []

    if not is_running:
        issues.append("Bot is NOT running (is_running=False).")

    is_risk_guard_active = risk_level == "HIGH" and sentiment == "BEARISH"
    ma_exposure = float(state.get("ma_regime_exposure", "1.0"))
    is_ma_regime_paused = ma_exposure <= 0.0

    if is_running and orders_count == 0:
        if is_risk_guard_active:
            print(
                "[NOTICE] Open orders count is 0 because Risk Guard is "
                "active (BEARISH / HIGH RISK)."
            )
        elif is_ma_regime_paused:
            print(
                "[NOTICE] Open orders count is 0 because 3-MA Regime Guard "
                "is at 0% exposure (benchmark below 50/150/200 daily MAs)."
            )
        else:
            issues.append(
                "POTENTIAL DEADLOCK: Bot is running with 0 open orders "
                "while Risk Guard is NOT engaged!"
            )

    # 4. Active Orders Check
    orders = fetch_json("/api/v1/orders")
    if isinstance(orders, list):
        if len(orders) != orders_count:
            issues.append(
                f"Mismatch: /status reports {orders_count} orders but "
                f"/orders returned {len(orders)}."
            )

    if issues:
        print("\n[DETECTED ISSUES]:")
        for iss in issues:
            print(f"  ❌ {iss}")
        return 1

    print(
        "\n✅ All systems normal: Bot is healthy and functioning as expected."
    )
    return 0


if __name__ == "__main__":
    sys.exit(run_diagnostics())
