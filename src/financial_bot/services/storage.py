"""Persistent SQLite state ledger and JSONL structured audit logging."""

import json
import logging
import sqlite3
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from financial_bot.config import Settings
from financial_bot.domain.breakout import BreakoutPosition, BreakoutSignal
from financial_bot.domain.dynamic_config import DynamicConfig
from financial_bot.domain.models import (
    AssetAllocation,
    AuditLogEntry,
    BotState,
    EquitySnapshot,
    GridLevel,
    Order,
    OrderSide,
    OrderStatus,
    OrderType,
)
from financial_bot.domain.tokens import (
    GroupByDimension,
    TimeframeMetrics,
    TokenUsageGroup,
    TokenUsageRecord,
    TokenUsageSummary,
)

logger = logging.getLogger(__name__)


class StorageService:
    """Manages persistent SQLite state storage and structured audit files."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.db_path = Path(settings.DB_PATH)
        self.audit_log_path = Path(settings.AUDIT_LOG_PATH)

        self._ensure_parent_directories()
        self._init_db()

    def _ensure_parent_directories(self) -> None:
        """Ensure parent directories exist for DB and audit files."""
        if self.db_path.parent:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        if self.audit_log_path.parent:
            self.audit_log_path.parent.mkdir(parents=True, exist_ok=True)

    def _get_connection(self) -> sqlite3.Connection:
        """Create and return a new SQLite database connection."""
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        """Initialize database schema with ACID tables."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS bot_state (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    is_running INTEGER NOT NULL,
                    dry_run INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    total_equity_usd TEXT NOT NULL,
                    realized_pnl TEXT NOT NULL,
                    starting_capital_usd TEXT NOT NULL DEFAULT '0.00',
                    open_orders_count INTEGER NOT NULL,
                    last_heartbeat TEXT NOT NULL
                )
                """
            )
            cursor.execute("PRAGMA table_info(bot_state)")
            columns = [row[1] for row in cursor.fetchall()]
            if "starting_capital_usd" not in columns:
                cursor.execute(
                    "ALTER TABLE bot_state ADD COLUMN "
                    "starting_capital_usd TEXT NOT NULL DEFAULT '0.00'"
                )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS asset_allocations (
                    symbol TEXT PRIMARY KEY,
                    allocated_usd TEXT NOT NULL,
                    manual_amount TEXT,
                    manual_percentage TEXT,
                    is_manual INTEGER NOT NULL,
                    is_active INTEGER NOT NULL
                )
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS grid_levels (
                    idx INTEGER NOT NULL,
                    symbol TEXT NOT NULL DEFAULT 'LTC/USDT',
                    buy_price TEXT NOT NULL,
                    sell_price TEXT NOT NULL,
                    qty TEXT NOT NULL,
                    active_order_id TEXT,
                    PRIMARY KEY (symbol, idx)
                )
                """
            )
            cols = cursor.execute("PRAGMA table_info(grid_levels)").fetchall()
            col_names = [c[1] for c in cols]
            if "symbol" not in col_names:
                cursor.execute(
                    "ALTER TABLE grid_levels "
                    "ADD COLUMN symbol TEXT NOT NULL DEFAULT 'LTC/USDT'"
                )
                cols = cursor.execute(
                    "PRAGMA table_info(grid_levels)"
                ).fetchall()

            pk_cols = [c[1] for c in cols if c[5] > 0]
            if pk_cols != ["symbol", "idx"] and pk_cols != ["idx", "symbol"]:
                cursor.execute(
                    """
                    CREATE TABLE grid_levels_migrated (
                        idx INTEGER NOT NULL,
                        symbol TEXT NOT NULL DEFAULT 'LTC/USDT',
                        buy_price TEXT NOT NULL,
                        sell_price TEXT NOT NULL,
                        qty TEXT NOT NULL,
                        active_order_id TEXT,
                        PRIMARY KEY (symbol, idx)
                    )
                    """
                )
                cursor.execute(
                    """
                    INSERT OR IGNORE INTO grid_levels_migrated (
                        idx, symbol, buy_price, sell_price, qty,
                        active_order_id
                    )
                    SELECT idx, symbol, buy_price, sell_price, qty,
                           active_order_id
                    FROM grid_levels
                    """
                )
                cursor.execute("DROP TABLE grid_levels")
                cursor.execute(
                    "ALTER TABLE grid_levels_migrated RENAME TO grid_levels"
                )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS orders (
                    id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    order_type TEXT NOT NULL,
                    price TEXT NOT NULL,
                    amount TEXT NOT NULL,
                    status TEXT NOT NULL,
                    filled TEXT NOT NULL,
                    remaining TEXT NOT NULL,
                    cost TEXT NOT NULL,
                    fee TEXT NOT NULL
                )
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS trade_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    symbol TEXT NOT NULL DEFAULT 'LTC/USDT',
                    buy_price TEXT NOT NULL,
                    sell_price TEXT NOT NULL,
                    amount TEXT NOT NULL,
                    pnl TEXT NOT NULL,
                    fee TEXT NOT NULL
                )
                """
            )
            try:
                cursor.execute(
                    "ALTER TABLE trade_history "
                    "ADD COLUMN symbol TEXT NOT NULL DEFAULT 'LTC/USDT'"
                )
            except sqlite3.OperationalError:
                pass
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS equity_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    total_equity_usd TEXT NOT NULL,
                    realized_pnl TEXT NOT NULL,
                    free_usdt TEXT NOT NULL
                )
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    action TEXT NOT NULL,
                    inputs_json TEXT NOT NULL,
                    metrics_json TEXT NOT NULL,
                    execution_status TEXT NOT NULL,
                    order_id TEXT
                )
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS bot_config (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    config_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS token_usage (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    caller TEXT NOT NULL,
                    model TEXT NOT NULL,
                    prompt_tokens INTEGER NOT NULL,
                    completion_tokens INTEGER NOT NULL,
                    total_tokens INTEGER NOT NULL,
                    cost_usd TEXT NOT NULL,
                    prompt_preview TEXT,
                    response_preview TEXT
                )
                """
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_token_usage_ts "
                "ON token_usage(timestamp)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_token_usage_caller "
                "ON token_usage(caller)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_token_usage_model "
                "ON token_usage(model)"
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS breakout_positions (
                    id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    status TEXT NOT NULL,
                    opened_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                )
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS breakout_signals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    probability TEXT NOT NULL,
                    is_actionable INTEGER NOT NULL,
                    payload_json TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def save_state(self, state: BotState) -> None:
        """Persist runtime bot state snapshot."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO bot_state (
                    id, is_running, dry_run, symbol,
                    total_equity_usd, realized_pnl,
                    starting_capital_usd,
                    open_orders_count, last_heartbeat
                ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    is_running = excluded.is_running,
                    dry_run = excluded.dry_run,
                    symbol = excluded.symbol,
                    total_equity_usd = excluded.total_equity_usd,
                    realized_pnl = excluded.realized_pnl,
                    starting_capital_usd = excluded.starting_capital_usd,
                    open_orders_count = excluded.open_orders_count,
                    last_heartbeat = excluded.last_heartbeat
                """,
                (
                    1 if state.is_running else 0,
                    1 if state.dry_run else 0,
                    state.symbol,
                    str(state.total_equity_usd),
                    str(state.realized_pnl),
                    str(state.starting_capital_usd),
                    state.open_orders_count,
                    state.last_heartbeat,
                ),
            )
            conn.commit()

    def load_state(self) -> BotState | None:
        """Load persisted runtime bot state if available."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT is_running, dry_run, symbol,
                       total_equity_usd, realized_pnl,
                       starting_capital_usd,
                       open_orders_count, last_heartbeat
                FROM bot_state WHERE id = 1
                """
            )
            row = cursor.fetchone()
            if row is None:
                return None
            allocations = self.load_allocations()
            active_symbols = [a.symbol for a in allocations if a.is_active]
            total_eq = Decimal(row["total_equity_usd"])
            realized = Decimal(row["realized_pnl"])
            row_keys = row.keys()
            starting_cap = (
                Decimal(row["starting_capital_usd"])
                if "starting_capital_usd" in row_keys
                and row["starting_capital_usd"]
                else Decimal("0.00")
            )
            net_profit = (
                total_eq - starting_cap
                if starting_cap > Decimal("0.00")
                else Decimal("0.00")
            )
            roi = (
                (net_profit / starting_cap * Decimal("100.00")).quantize(
                    Decimal("0.01")
                )
                if starting_cap > Decimal("0.00")
                else Decimal("0.00")
            )
            unrealized = net_profit - realized

            return BotState(
                is_running=bool(row["is_running"]),
                dry_run=bool(row["dry_run"]),
                symbol=row["symbol"],
                total_equity_usd=total_eq,
                realized_pnl=realized,
                starting_capital_usd=starting_cap,
                net_profit_usd=net_profit,
                roi_pct=roi,
                unrealized_pnl=unrealized,
                open_orders_count=int(row["open_orders_count"]),
                last_heartbeat=row["last_heartbeat"],
                active_symbols=active_symbols,
                allocations=allocations,
            )

    def save_allocations(self, allocations: list[AssetAllocation]) -> None:
        """Persist asset allocation settings."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            for alloc in allocations:
                cursor.execute(
                    """
                    INSERT INTO asset_allocations (
                        symbol, allocated_usd, manual_amount,
                        manual_percentage, is_manual, is_active
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(symbol) DO UPDATE SET
                        allocated_usd = excluded.allocated_usd,
                        manual_amount = excluded.manual_amount,
                        manual_percentage = excluded.manual_percentage,
                        is_manual = excluded.is_manual,
                        is_active = excluded.is_active
                    """,
                    (
                        alloc.symbol,
                        str(alloc.allocated_usd),
                        (
                            str(alloc.manual_amount)
                            if alloc.manual_amount is not None
                            else None
                        ),
                        (
                            str(alloc.manual_percentage)
                            if alloc.manual_percentage is not None
                            else None
                        ),
                        1 if alloc.is_manual else 0,
                        1 if alloc.is_active else 0,
                    ),
                )
            conn.commit()

    def load_allocations(self) -> list[AssetAllocation]:
        """Load asset allocation settings from SQLite."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT symbol, allocated_usd, manual_amount,
                       manual_percentage, is_manual, is_active
                FROM asset_allocations
                """
            )
            rows = cursor.fetchall()
            return [
                AssetAllocation(
                    symbol=r["symbol"],
                    allocated_usd=Decimal(r["allocated_usd"]),
                    manual_amount=(
                        Decimal(r["manual_amount"])
                        if r["manual_amount"]
                        else None
                    ),
                    manual_percentage=(
                        Decimal(r["manual_percentage"])
                        if r["manual_percentage"]
                        else None
                    ),
                    is_manual=bool(r["is_manual"]),
                    is_active=bool(r["is_active"]),
                )
                for r in rows
            ]

    def save_grid_levels(
        self, levels: list[GridLevel], symbol: str = "LTC/USDT"
    ) -> None:
        """Persist active grid levels with Decimal preservation."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM grid_levels WHERE symbol = ?", (symbol,)
            )
            for lvl in levels:
                cursor.execute(
                    """
                    INSERT INTO grid_levels (
                        idx, symbol, buy_price, sell_price, qty,
                        active_order_id
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        lvl.index,
                        symbol,
                        str(lvl.buy_price),
                        str(lvl.sell_price),
                        str(lvl.qty),
                        lvl.active_order_id,
                    ),
                )
            conn.commit()

    def load_grid_levels(self, symbol: str | None = None) -> list[GridLevel]:
        """Load persisted grid levels from SQLite."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            if symbol is not None:
                cursor.execute(
                    """
                    SELECT idx, symbol, buy_price, sell_price, qty,
                           active_order_id
                    FROM grid_levels WHERE symbol = ? ORDER BY idx ASC
                    """,
                    (symbol,),
                )
            else:
                cursor.execute(
                    """
                    SELECT idx, symbol, buy_price, sell_price, qty,
                           active_order_id
                    FROM grid_levels ORDER BY idx ASC
                    """
                )
            rows = cursor.fetchall()
            levels: list[GridLevel] = []
            for r in rows:
                sym = (
                    r["symbol"]
                    if "symbol" in r.keys()
                    else symbol or "LTC/USDT"
                )
                levels.append(
                    GridLevel(
                        index=int(r["idx"]),
                        symbol=sym,
                        buy_price=Decimal(r["buy_price"]),
                        sell_price=Decimal(r["sell_price"]),
                        qty=Decimal(r["qty"]),
                        active_order_id=r["active_order_id"],
                    )
                )
            return levels

    def save_order(self, order: Order) -> None:
        """Insert or update order in persistent database."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO orders (
                    id, symbol, side, order_type, price, amount,
                    status, filled, remaining, cost, fee
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    status = excluded.status,
                    filled = excluded.filled,
                    remaining = excluded.remaining,
                    cost = excluded.cost,
                    fee = excluded.fee
                """,
                (
                    order.id,
                    order.symbol,
                    order.side.value,
                    order.order_type.value,
                    str(order.price),
                    str(order.amount),
                    order.status.value,
                    str(order.filled),
                    str(order.remaining),
                    str(order.cost),
                    str(order.fee),
                ),
            )
            conn.commit()

    def delete_order(self, order_id: str) -> None:
        """Remove order from active orders table."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM orders WHERE id = ?", (order_id,))
            conn.commit()

    def clear_active_orders(self, symbol: str | None = None) -> None:
        """Clear active orders, optionally scoped to a single symbol."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            if symbol is not None:
                cursor.execute(
                    "DELETE FROM orders WHERE symbol = ?",
                    (symbol,),
                )
            else:
                cursor.execute("DELETE FROM orders")
            conn.commit()

    def load_active_orders(
        self, symbol: str | None = None
    ) -> dict[str, Order]:
        """Load active open orders, optionally filtered by symbol."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            if symbol is not None:
                cursor.execute(
                    """
                    SELECT id, symbol, side, order_type, price, amount,
                           status, filled, remaining, cost, fee
                    FROM orders WHERE status = 'open' AND symbol = ?
                    """,
                    (symbol,),
                )
            else:
                cursor.execute(
                    """
                    SELECT id, symbol, side, order_type, price, amount,
                           status, filled, remaining, cost, fee
                    FROM orders WHERE status = 'open'
                    """
                )
            rows = cursor.fetchall()
            orders: dict[str, Order] = {}
            for r in rows:
                orders[r["id"]] = Order(
                    id=r["id"],
                    symbol=r["symbol"],
                    side=OrderSide(r["side"]),
                    order_type=OrderType(r["order_type"]),
                    price=Decimal(r["price"]),
                    amount=Decimal(r["amount"]),
                    status=OrderStatus(r["status"]),
                    filled=Decimal(r["filled"]),
                    remaining=Decimal(r["remaining"]),
                    cost=Decimal(r["cost"]),
                    fee=Decimal(r["fee"]),
                )
            return orders

    def record_trade(self, trade: dict[str, Any]) -> None:
        """Persist executed trade into trade history."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO trade_history (
                    timestamp, symbol, buy_price, sell_price, amount, pnl, fee
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(trade.get("timestamp", "")),
                    str(trade.get("symbol", "LTC/USDT")),
                    str(trade.get("buy_price", "0.0")),
                    str(trade.get("sell_price", "0.0")),
                    str(trade.get("amount", "0.0")),
                    str(trade.get("pnl", "0.0")),
                    str(trade.get("fee", "0.0")),
                ),
            )
            conn.commit()

    def load_trade_history(
        self, symbol: str | None = None
    ) -> list[dict[str, Any]]:
        """Retrieve trade history records."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            if symbol is not None:
                cursor.execute(
                    """
                    SELECT timestamp, symbol, buy_price, sell_price, amount,
                           pnl, fee
                    FROM trade_history WHERE symbol = ? ORDER BY id DESC
                    """,
                    (symbol,),
                )
            else:
                cursor.execute(
                    """
                    SELECT timestamp, symbol, buy_price, sell_price, amount,
                           pnl, fee
                    FROM trade_history ORDER BY id DESC
                    """
                )
            rows = cursor.fetchall()
            return [
                {
                    "timestamp": r["timestamp"],
                    "symbol": (
                        r["symbol"] if "symbol" in r.keys() else "LTC/USDT"
                    ),
                    "buy_price": r["buy_price"],
                    "sell_price": r["sell_price"],
                    "amount": r["amount"],
                    "pnl": r["pnl"],
                    "fee": r["fee"],
                }
                for r in rows
            ]

    def get_total_realized_pnl(self, symbol: str | None = None) -> Decimal:
        """Sum realized PnL across trade_history using strict Decimal math."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            if symbol is not None:
                cursor.execute(
                    "SELECT pnl FROM trade_history WHERE symbol = ?",
                    (symbol,),
                )
            else:
                cursor.execute("SELECT pnl FROM trade_history")
            rows = cursor.fetchall()

        total = Decimal("0.00")
        for row in rows:
            if row["pnl"]:
                total += Decimal(str(row["pnl"]))
        return total

    def save_equity_snapshot(self, snapshot: EquitySnapshot) -> None:
        """Persist timestamped equity and PnL snapshot."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO equity_snapshots (
                    timestamp, total_equity_usd, realized_pnl, free_usdt
                ) VALUES (?, ?, ?, ?)
                """,
                (
                    snapshot.timestamp,
                    str(snapshot.total_equity_usd),
                    str(snapshot.realized_pnl),
                    str(snapshot.free_usdt),
                ),
            )
            conn.commit()

    def load_equity_history(self, limit: int = 100) -> list[EquitySnapshot]:
        """Retrieve recent historical equity snapshots ordered by time."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT timestamp, total_equity_usd, realized_pnl, free_usdt
                FROM (
                    SELECT id, timestamp, total_equity_usd, realized_pnl,
                           free_usdt
                    FROM equity_snapshots
                    ORDER BY id DESC LIMIT ?
                )
                ORDER BY id ASC
                """,
                (limit,),
            )
            rows = cursor.fetchall()
            return [
                EquitySnapshot(
                    timestamp=r["timestamp"],
                    total_equity_usd=Decimal(r["total_equity_usd"]),
                    realized_pnl=Decimal(r["realized_pnl"]),
                    free_usdt=Decimal(r["free_usdt"]),
                )
                for r in rows
            ]

    def clear_equity_history(self) -> None:
        """Clear historical equity snapshots to reset performance baseline."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM equity_snapshots")
            conn.commit()

    def record_audit(self, entry: AuditLogEntry) -> None:
        """Save audit record to SQLite table and append line to JSONL file."""
        inputs_json = json.dumps(entry.inputs)
        metrics_json = json.dumps(entry.metrics)

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO audit_logs (
                    timestamp, action, inputs_json,
                    metrics_json, execution_status, order_id
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    entry.timestamp,
                    entry.action,
                    inputs_json,
                    metrics_json,
                    entry.execution_status,
                    entry.order_id,
                ),
            )
            conn.commit()

        # Append to JSONL file
        try:
            line = entry.model_dump_json() + "\n"
            with open(self.audit_log_path, "a", encoding="utf-8") as f:
                f.write(line)
        except Exception as exc:
            logger.warning("Failed to append to audit log file: %s", exc)

    def load_audit_logs(self, limit: int = 50) -> list[AuditLogEntry]:
        """Retrieve recent audit log entries."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT timestamp, action, inputs_json,
                       metrics_json, execution_status, order_id
                FROM audit_logs
                ORDER BY id DESC LIMIT ?
                """,
                (limit,),
            )
            rows = cursor.fetchall()
            entries: list[AuditLogEntry] = []
            for r in rows:
                entries.append(
                    AuditLogEntry(
                        timestamp=r["timestamp"],
                        action=r["action"],
                        inputs=json.loads(r["inputs_json"]),
                        metrics=json.loads(r["metrics_json"]),
                        execution_status=r["execution_status"],
                        order_id=r["order_id"],
                    )
                )
            return entries

    def get_dynamic_config(self) -> DynamicConfig:
        """Retrieve dynamic configuration or initialize defaults."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT config_json FROM bot_config WHERE id = 1")
            row = cursor.fetchone()
            if row is not None:
                try:
                    data = json.loads(row["config_json"])
                    return DynamicConfig(**data)
                except Exception as exc:
                    logger.warning("Failed parsing dynamic config: %s", exc)

        default_cfg = DynamicConfig(
            max_capital_usd=None,
            use_real_balance=not self.settings.DRY_RUN,
            auto_discover_balance_assets=True,
            custom_symbols=list(self.settings.SUPPORTED_SYMBOLS),
            max_active_coins=self.settings.MAX_ACTIVE_COINS,
            min_coin_allocation_usd=self.settings.MIN_COIN_ALLOCATION_USD,
            grid_num_levels=self.settings.GRID_NUM_LEVELS,
            dynamic_grid_spread_pct=self.settings.DYNAMIC_GRID_SPREAD_PCT,
            allocation_mode=self.settings.DEFAULT_ALLOCATION_MODE,
            poll_interval_seconds=self.settings.POLL_INTERVAL_SECONDS,
        )
        self.save_dynamic_config(default_cfg)
        return default_cfg

    def save_dynamic_config(self, config: DynamicConfig) -> None:
        """Persist dynamic configuration to SQLite database."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cfg_json = config.model_dump_json()
            cursor.execute(
                """
                INSERT INTO bot_config (id, config_json, updated_at)
                VALUES (1, ?, datetime('now'))
                ON CONFLICT(id) DO UPDATE SET
                    config_json = excluded.config_json,
                    updated_at = excluded.updated_at
                """,
                (cfg_json,),
            )
            conn.commit()

    def record_token_usage(self, record: TokenUsageRecord) -> None:
        """Persist a single LLM token usage record to database."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO token_usage (
                    timestamp, caller, model, prompt_tokens,
                    completion_tokens, total_tokens, cost_usd,
                    prompt_preview, response_preview
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.timestamp,
                    record.caller,
                    record.model,
                    record.prompt_tokens,
                    record.completion_tokens,
                    record.total_tokens,
                    str(record.cost_usd),
                    record.prompt_preview,
                    record.response_preview,
                ),
            )
            conn.commit()

    def _query_timeframe_metrics(
        self, cursor: sqlite3.Cursor, since_iso: str | None = None
    ) -> TimeframeMetrics:
        """Helper to query token aggregates from SQLite."""
        query = (
            "SELECT "
            "COALESCE(SUM(prompt_tokens), 0), "
            "COALESCE(SUM(completion_tokens), 0), "
            "COALESCE(SUM(total_tokens), 0), "
            "COALESCE(SUM(CAST(cost_usd AS REAL)), 0.0), "
            "COUNT(*) "
            "FROM token_usage"
        )
        params: list[Any] = []
        if since_iso is not None:
            query += " WHERE timestamp >= ?"
            params.append(since_iso)
        cursor.execute(query, params)
        row = cursor.fetchone()
        cost_val = Decimal(str(round(row[3], 6))).quantize(Decimal("0.000001"))
        return TimeframeMetrics(
            prompt_tokens=int(row[0]),
            completion_tokens=int(row[1]),
            total_tokens=int(row[2]),
            cost_usd=cost_val,
            request_count=int(row[4]),
        )

    def get_token_usage_summary(self) -> TokenUsageSummary:
        """Retrieve token consumption & cost totals across time horizons."""
        now = datetime.now(UTC)
        today_start = now.replace(
            hour=0, minute=0, second=0, microsecond=0
        ).isoformat()
        week_start = (now - timedelta(days=7)).isoformat()
        month_start = (now - timedelta(days=30)).isoformat()

        with self._get_connection() as conn:
            cursor = conn.cursor()
            today_metrics = self._query_timeframe_metrics(cursor, today_start)
            week_metrics = self._query_timeframe_metrics(cursor, week_start)
            month_metrics = self._query_timeframe_metrics(cursor, month_start)
            all_time_metrics = self._query_timeframe_metrics(cursor, None)

        return TokenUsageSummary(
            today=today_metrics,
            this_week=week_metrics,
            this_month=month_metrics,
            all_time=all_time_metrics,
        )

    def get_token_usage_history(
        self,
        limit: int = 100,
        offset: int = 0,
        caller: str | None = None,
        model: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> list[TokenUsageRecord]:
        """Query detailed message logs with dynamic filters and pagination."""
        query = (
            "SELECT id, timestamp, caller, model, prompt_tokens, "
            "completion_tokens, total_tokens, cost_usd, prompt_preview, "
            "response_preview FROM token_usage"
        )
        conditions: list[str] = []
        params: list[Any] = []

        if caller:
            conditions.append("caller = ?")
            params.append(caller)
        if model:
            conditions.append("model = ?")
            params.append(model)
        if date_from:
            conditions.append("timestamp >= ?")
            params.append(date_from)
        if date_to:
            conditions.append("timestamp <= ?")
            params.append(date_to)

        if conditions:
            query += " WHERE " + " AND ".join(conditions)

        query += " ORDER BY id DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, params)
            rows = cursor.fetchall()
            return [
                TokenUsageRecord(
                    id=row["id"],
                    timestamp=row["timestamp"],
                    caller=row["caller"],
                    model=row["model"],
                    prompt_tokens=row["prompt_tokens"],
                    completion_tokens=row["completion_tokens"],
                    total_tokens=row["total_tokens"],
                    cost_usd=Decimal(row["cost_usd"]),
                    prompt_preview=row["prompt_preview"],
                    response_preview=row["response_preview"],
                )
                for row in rows
            ]

    def get_token_usage_breakdown(
        self, group_by: GroupByDimension = "day"
    ) -> list[TokenUsageGroup]:
        """Group and aggregate token usage by day, caller, or model."""
        if group_by == "caller":
            key_expr = "caller"
        elif group_by == "model":
            key_expr = "model"
        else:
            key_expr = "SUBSTR(timestamp, 1, 10)"

        query = f"""
            SELECT
                {key_expr} AS group_key,
                COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                COALESCE(SUM(total_tokens), 0) AS total_tokens,
                COALESCE(SUM(CAST(cost_usd AS REAL)), 0.0) AS cost_usd,
                COUNT(*) AS request_count
            FROM token_usage
            GROUP BY {key_expr}
            ORDER BY group_key DESC
        """

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query)
            rows = cursor.fetchall()
            return [
                TokenUsageGroup(
                    group_key=str(row["group_key"] or "unknown"),
                    prompt_tokens=int(row["prompt_tokens"]),
                    completion_tokens=int(row["completion_tokens"]),
                    total_tokens=int(row["total_tokens"]),
                    cost_usd=Decimal(str(round(row["cost_usd"], 6))).quantize(
                        Decimal("0.000001")
                    ),
                    request_count=int(row["request_count"]),
                )
                for row in rows
            ]

    def save_breakout_position(self, position: BreakoutPosition) -> None:
        """Persist or update a breakout trade position."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO breakout_positions (
                    id, symbol, status, opened_at, payload_json
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    status = excluded.status,
                    payload_json = excluded.payload_json
                """,
                (
                    position.id,
                    position.symbol,
                    position.status.value,
                    position.opened_at,
                    position.model_dump_json(),
                ),
            )
            conn.commit()

    def load_breakout_positions(
        self, status: str | None = None
    ) -> list[BreakoutPosition]:
        """Load persisted breakout positions optionally filtered by status."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            if status is not None:
                cursor.execute(
                    """
                    SELECT payload_json FROM breakout_positions
                    WHERE status = ? ORDER BY opened_at DESC
                    """,
                    (status,),
                )
            else:
                cursor.execute(
                    """
                    SELECT payload_json FROM breakout_positions
                    ORDER BY opened_at DESC
                    """
                )
            rows = cursor.fetchall()
            return [
                BreakoutPosition.model_validate_json(r["payload_json"])
                for r in rows
            ]

    def save_breakout_signals(self, signals: list[BreakoutSignal]) -> None:
        """Persist a batch of scanned breakout signals."""
        if not signals:
            return
        with self._get_connection() as conn:
            cursor = conn.cursor()
            for sig in signals:
                cursor.execute(
                    """
                    INSERT INTO breakout_signals (
                        timestamp, symbol, probability,
                        is_actionable, payload_json
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        sig.timestamp,
                        sig.symbol,
                        str(sig.probability),
                        1 if sig.is_actionable else 0,
                        sig.model_dump_json(),
                    ),
                )
            conn.commit()

    def load_breakout_signals(self, limit: int = 50) -> list[BreakoutSignal]:
        """Load most recent scanned breakout signals."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT payload_json FROM breakout_signals
                ORDER BY id DESC LIMIT ?
                """,
                (limit,),
            )
            rows = cursor.fetchall()
            return [
                BreakoutSignal.model_validate_json(r["payload_json"])
                for r in rows
            ]
