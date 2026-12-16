# AGENTS.md

Guidelines for AI coding agents and contributors working in this repository.

## Project Overview

Automated multi-crypto spot grid trading bot (`financial_bot`) built with FastAPI,
CCXT (Bybit/Binance), SQLite persistence, LangChain/OpenAI sentiment & asset
evaluation (with local rule-based fallback), and a Vue + Vite + Tailwind CSS
dashboard in `frontend/`.

## Repository Structure

- `src/financial_bot/config.py`: Pydantic `Settings` loaded from `BOT_*` env vars.
- `src/financial_bot/domain/`: Pure domain models, token cost tables, and strict
  `Decimal` math (`math.py`).
- `src/financial_bot/services/`:
  - `exchange.py`: Async CCXT wrapper (spot only; withdrawals strictly blocked).
  - `strategy.py`: Grid level calculation and order execution.
  - `portfolio.py`: Multi-asset portfolio state, equity, and PnL accounting.
  - `evaluator.py`: Autonomous LLM + rule-based asset allocation ranking.
  - `sentiment.py`: Macro RSS news sentiment & risk classification.
  - `storage.py`: SQLite persistence (`data/bot.db`).
- `src/financial_bot/api/v1/`: FastAPI REST endpoints (`/api/v1/...`).
- `frontend/`: Vue 3 + TypeScript + Vite web dashboard (built assets in
  `frontend/dist/`).
- `scripts/monitor_health.py`: CLI health check script (targets `BOT_BASE_URL`,
  default `http://localhost:8000`).
- `tests/`: Pytest suite.

## Development & Verification Commands

```bash
# Install/sync dependencies
uv sync --extra dev

# Run tests
uv run pytest

# Run tests with branch coverage (target >= 95%)
uv run pytest --cov=src/financial_bot --cov-branch --cov-report=term-missing

# Lint & formatting checks
uv run ruff check .
uv run ruff format --check .

# Strict type checking
uv run mypy src

# Run locally (dry-run by default)
uv run uvicorn financial_bot.main:app --host 0.0.0.0 --port 8000
```

## Coding & Safety Rules

1. **Strict `Decimal` Financial Math**: Never use `float` for prices, amounts,
   balances, fees, or PnL. Always use `Decimal` and exchange quantization
   helpers in `src/financial_bot/domain/math.py`.
2. **PEP 8 Line Length**: Keep Python lines <= 79 characters (enforced by
   `ruff.toml` / `pyproject.toml`).
3. **Type Safety**: `mypy` runs in `strict = true` mode; all functions must
   have full type annotations.
4. **Safety Defaults**:
   - `BOT_DRY_RUN` defaults to `True`. Never enable live trading in defaults or
     tests.
   - `ExchangeService.withdraw()` is permanently blocked and must never be
     weakened.
5. **Secrets & Runtime Artifacts**: Never commit `.env`, API keys, `data/*.db`,
   or `logs/*.jsonl`. Use `.env.example` for documenting new configuration keys.

## Git Workflow (Gitflow)

- **Always use Gitflow branches**: Create a dedicated branch from `main`
  (`feature/<name>`, `bugfix/<name>`, `hotfix/<name>`, or `docs/<name>`) for
  every change. Never commit directly to `main`.
- **Pull Requests & Releases**: Open a Pull Request against `main`, verify
  checks pass, merge via PR, and tag releases (`vX.Y.Z`) from `main`.
- **Avoid `git cherry-pick`**: Do not cherry-pick commits across branches;
  always branch cleanly from `main` and merge through PRs.

