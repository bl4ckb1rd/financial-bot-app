# Financial Bot — Multi-Crypto Spot Grid Trading Bot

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
