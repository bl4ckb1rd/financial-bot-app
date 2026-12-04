# LTC/USDT Automated Spot Trading Bot

Production-ready, deterministic cryptocurrency spot trading bot for LTC/USDT
with a starting balance of \$100 USD, designed following the KISS principle.

## Features

- **Strict Decimal Financial Math**: Zero-float policy for currency, prices,
  amounts, balances, fees, and PnL. Explicit quantization matching exchange
  tick rules.
- **FastAPI Headless REST API**: Full `/api/v1/` endpoints for tickers, orders,
  balances, sentiment, and bot lifecycle.
- **HTMX + Tailwind CSS Dashboard**: Lightweight server-driven UI with live
  refresh and manual emergency stop switch.
- **CCXT Asynchronous Integration**: Binance Spot interface with sandbox/testnet
  support, simulated paper-trading mode by default, and hard-coded withdrawal
  prevention.
- **LangChain Sentiment Guard**: Asynchronous, out-of-band macro news sentiment
  and risk classification (`BULLISH`, `BEARISH`, `NEUTRAL`, `RISK_LEVEL`).
- **Deterministic Grid Strategy**: Micro-grid strategy tailored for \$100
  capital with minimum notional safety checks.
- **High Test Quality**: >=95% branch coverage with comprehensive edge-case
  coverage.

## Quickstart

```bash
# Sync dependencies
uv sync --extra dev

# Run test suite with coverage
uv run pytest --cov=src/ltc_bot --cov-branch --cov-report=term-missing

# Run code linter and formatter
uv run ruff check .
uv run ruff format --check .

# Run static type checker
uv run mypy src

# Start the application server
uv run uvicorn src.ltc_bot.main:app --host 0.0.0.0 --port 8000
```
