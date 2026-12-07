# Financial Bot — Multi-Crypto Spot Grid Trading Bot

## Disclaimer

> [!WARNING]
> **Use at Your Own Risk — Not Financial Advice**

This software is a **personal, experimental, and educational project**
provided **"AS IS"**, without warranty of any kind, express or implied,
including but not limited to the warranties of merchantability, fitness for a
particular purpose, and noninfringement.

- **No Financial Advice**: Nothing in this repository constitutes financial,
  investment, trading, legal, or tax advice. The author is not a licensed
  financial advisor or broker-dealer.
- **High Risk of Loss**: Cryptocurrency trading involves substantial risk of
  loss and is not suitable for every investor. Automated trading software can
  malfunction, misinterpret market conditions, or incur significant losses due
  to market volatility, exchange downtime, API changes, or software bugs.
- **No Guarantee of Performance**: Past results, simulations, or dry-run
  (paper trading) metrics do not guarantee future performance.
- **Limitation of Liability**: In no event shall the author or contributors be
  liable for any claim, damages, financial losses, lost profits, or other
  liability arising from the use, misuse, or inability to use this software.

By downloading, running, or modifying this software, you acknowledge that you
are **solely responsible** for your own trading decisions, API credentials,
risk management, and compliance with applicable laws in your jurisdiction.

---

Automated, deterministic multi-cryptocurrency spot grid trading bot
(`financial_bot`) built with FastAPI, CCXT (Bybit/Binance), SQLite persistence,
LangChain/OpenAI sentiment & asset evaluation (with local rule-based fallback),
and a Vue 3 + TypeScript + Vite + Tailwind CSS dashboard.

## Features

- **Strict `Decimal` Financial Math**: Zero-float policy for prices, amounts,
  balances, fees, and PnL. Explicit quantization matching exchange tick rules.
- **Multi-Crypto Portfolio & Dynamic Grid Strategy**: Automated spot grid
  allocation across supported pairs (`BTC/USDT`, `ETH/USDT`, `BNB/USDT`,
  `SOL/USDT`, `LTC/USDT`, `XRP/USDT`) with fee-aware spread floors.
- **CCXT Asynchronous Integration**: Supports Bybit and Binance Spot with
  sandbox/testnet support, dry-run paper-trading mode by default, optional
  SOCKS5 proxy, and permanently blocked withdrawals.
- **AI Sentiment & Asset Evaluator**: Asynchronous macro RSS news sentiment
  (`BULLISH`, `BEARISH`, `NEUTRAL`, `RISK_LEVEL`) and autonomous asset
  ranking via OpenAI (`gpt-4o-mini`) with automatic local rule-based fallback.
- **FastAPI REST API & Vue 3 Dashboard**: Full `/api/v1/` endpoints and live
  SPA dashboard in `frontend/`.
- **High Test Quality**: Strict `mypy` type checking and >=95% branch coverage.

## Quickstart

```bash
# Copy environment template and configure your keys
cp .env.example .env

# Sync dependencies
uv sync --extra dev

# Run test suite with branch coverage
uv run pytest --cov=src/financial_bot --cov-branch --cov-report=term-missing

# Run code linter, formatter check, and strict type checker
uv run ruff check .
uv run ruff format --check .
uv run mypy src

# Start the application server (dry-run by default)
uv run uvicorn financial_bot.main:app --host 0.0.0.0 --port 8000
```

## Exchange Setup (Bybit)

> [!IMPORTANT]
> **IP-Restricted API Keys Required for Live Trading**

On Bybit Unified Trading Accounts (UTA), Read-Write API keys without IP
restrictions (`*`) may fail with `retCode 10005 (Permission denied)` on
`v5/account/wallet-balance`, `v5/order/realtime`, and `v5/order/create`.

When creating your Bybit API key for live trading (`BOT_DRY_RUN=false`):
1. Enable **IP Restriction** and bind the key to your server's public egress
   IP address (this also prevents the 90-day key expiration).
2. Grant **Read-Write** with **Spot Trade** (and **Contract/Unified** order
   permissions if available on your account, or **Account Transfer** for the
   built-in balance fallback).
3. Keep **Withdrawals** disabled.
