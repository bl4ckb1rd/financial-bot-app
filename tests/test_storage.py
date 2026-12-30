"""Unit tests for SQLite persistent storage and audit logging."""

from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest

from financial_bot.config import Settings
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
from financial_bot.services.storage import StorageService


@pytest.fixture
def storage(tmp_path: Path) -> StorageService:
    """Provide isolated StorageService in temporary directory."""
    db_file = tmp_path / "test_data" / "bot.db"
    audit_file = tmp_path / "test_logs" / "audit.jsonl"
    settings = Settings(
        DB_PATH=str(db_file),
        AUDIT_LOG_PATH=str(audit_file),
    )
    return StorageService(settings=settings)


def test_save_and_load_state(storage: StorageService) -> None:
    """Verify persisting and retrieving BotState."""
    assert storage.load_state() is None

    state = BotState(
        is_running=True,
        dry_run=True,
        symbol="LTC/USDT",
        total_equity_usd=Decimal("100.50"),
        realized_pnl=Decimal("2.75"),
        open_orders_count=4,
        last_heartbeat="2026-09-28T12:00:00Z",
    )
    storage.save_state(state)

    loaded = storage.load_state()
    assert loaded is not None
    assert loaded.is_running is True
    assert loaded.dry_run is True
    assert loaded.symbol == "LTC/USDT"
    assert loaded.total_equity_usd == Decimal("100.50")
    assert loaded.realized_pnl == Decimal("2.75")
    assert loaded.open_orders_count == 4

    # Update state
    state.realized_pnl = Decimal("5.25")
    storage.save_state(state)
    updated = storage.load_state()
    assert updated is not None
    assert updated.realized_pnl == Decimal("5.25")


def test_save_and_load_grid_levels(storage: StorageService) -> None:
    """Verify saving and retrieving grid levels with exact Decimal values."""
    assert storage.load_grid_levels() == []

    levels = [
        GridLevel(
            index=0,
            buy_price=Decimal("60.00"),
            sell_price=Decimal("64.00"),
            qty=Decimal("0.333"),
            active_order_id="order-1",
        ),
        GridLevel(
            index=1,
            buy_price=Decimal("64.00"),
            sell_price=Decimal("68.00"),
            qty=Decimal("0.312"),
            active_order_id=None,
        ),
    ]
    storage.save_grid_levels(levels)

    loaded = storage.load_grid_levels()
    assert len(loaded) == 2
    assert loaded[0].index == 0
    assert loaded[0].buy_price == Decimal("60.00")
    assert loaded[0].sell_price == Decimal("64.00")
    assert loaded[0].qty == Decimal("0.333")
    assert loaded[0].active_order_id == "order-1"
    assert loaded[1].active_order_id is None


def test_order_crud_operations(storage: StorageService) -> None:
    """Verify order creation, retrieval, updating, and deletion."""
    assert storage.load_active_orders() == {}

    order = Order(
        id="ord-1",
        symbol="LTC/USDT",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        price=Decimal("65.00"),
        amount=Decimal("0.100"),
        status=OrderStatus.OPEN,
    )
    storage.save_order(order)

    active = storage.load_active_orders()
    assert len(active) == 1
    assert "ord-1" in active
    assert active["ord-1"].price == Decimal("65.00")

    # Update order status to closed
    order.status = OrderStatus.CLOSED
    order.filled = Decimal("0.100")
    storage.save_order(order)
    assert storage.load_active_orders() == {}

    # Delete order
    storage.delete_order("ord-1")
    assert storage.load_active_orders() == {}

    # Clear active orders
    order2 = Order(
        id="ord-2",
        symbol="LTC/USDT",
        side=OrderSide.SELL,
        order_type=OrderType.LIMIT,
        price=Decimal("75.00"),
        amount=Decimal("0.100"),
        status=OrderStatus.OPEN,
    )
    storage.save_order(order2)
    assert len(storage.load_active_orders()) == 1
    storage.clear_active_orders()
    assert storage.load_active_orders() == {}


def test_trade_history_operations(storage: StorageService) -> None:
    """Verify recording and loading trade history."""
    assert storage.load_trade_history() == []

    trade = {
        "timestamp": "2026-09-28T12:00:00Z",
        "buy_price": "60.00",
        "sell_price": "65.00",
        "amount": "0.100",
        "pnl": "0.48",
        "fee": "0.02",
    }
    storage.record_trade(trade)

    history = storage.load_trade_history()
    assert len(history) == 1
    assert history[0]["buy_price"] == "60.00"
    assert history[0]["pnl"] == "0.48"


def test_audit_log_operations(storage: StorageService) -> None:
    """Verify writing audit records to DB and appending to JSONL file."""
    assert storage.load_audit_logs() == []

    entry = AuditLogEntry(
        timestamp="2026-09-28T12:00:00Z",
        action="ORDER_DISPATCH",
        inputs={"side": "buy", "price": "60.00"},
        metrics={"notional": "19.98"},
        execution_status="SUCCESS",
        order_id="ord-test",
    )
    storage.record_audit(entry)

    # Check SQLite retrieval
    logs = storage.load_audit_logs(limit=10)
    assert len(logs) == 1
    assert logs[0].action == "ORDER_DISPATCH"
    assert logs[0].order_id == "ord-test"
    assert logs[0].inputs["price"] == "60.00"

    # Check JSONL file on disk
    assert storage.audit_log_path.exists()
    content = storage.audit_log_path.read_text(encoding="utf-8")
    assert "ORDER_DISPATCH" in content
    assert "ord-test" in content


def test_audit_log_file_write_error(storage: StorageService) -> None:
    """Verify audit recording handles file append errors gracefully."""
    entry = AuditLogEntry(
        timestamp="2026-09-28T12:00:00Z",
        action="TEST_ACTION",
        inputs={},
        metrics={},
        execution_status="FAILED",
    )
    with patch("builtins.open", side_effect=OSError("Disk write error")):
        # Should record in DB without crashing
        storage.record_audit(entry)
        logs = storage.load_audit_logs()
        assert len(logs) == 1
        assert logs[0].action == "TEST_ACTION"


def test_allocations_crud(storage: StorageService) -> None:
    """Verify persisting and reading asset allocations in SQLite."""
    assert storage.load_allocations() == []

    allocs = [
        AssetAllocation(
            symbol="BTC/USDT",
            allocated_usd=Decimal("50.00"),
            manual_amount=Decimal("50.00"),
            is_manual=True,
            is_active=True,
        ),
        AssetAllocation(
            symbol="ETH/USDT",
            allocated_usd=Decimal("50.00"),
            manual_percentage=Decimal("0.50"),
            is_manual=True,
            is_active=True,
        ),
    ]
    storage.save_allocations(allocs)

    loaded = storage.load_allocations()
    assert len(loaded) == 2
    btc = next(a for a in loaded if a.symbol == "BTC/USDT")
    assert btc.allocated_usd == Decimal("50.00")
    assert btc.manual_amount == Decimal("50.00")
    assert btc.is_manual is True

    eth = next(a for a in loaded if a.symbol == "ETH/USDT")
    assert eth.manual_percentage == Decimal("0.50")


def test_multi_symbol_grid_and_orders(storage: StorageService) -> None:
    """Verify saving grid levels and loading active orders per symbol."""
    levels_btc = [
        GridLevel(
            index=0,
            symbol="BTC/USDT",
            buy_price=Decimal("60000.00"),
            sell_price=Decimal("65000.00"),
            qty=Decimal("0.001"),
        )
    ]
    levels_eth = [
        GridLevel(
            index=0,
            symbol="ETH/USDT",
            buy_price=Decimal("2500.00"),
            sell_price=Decimal("2600.00"),
            qty=Decimal("0.020"),
        )
    ]
    storage.save_grid_levels(levels_btc, symbol="BTC/USDT")
    storage.save_grid_levels(levels_eth, symbol="ETH/USDT")

    btc_loaded = storage.load_grid_levels("BTC/USDT")
    eth_loaded = storage.load_grid_levels("ETH/USDT")
    assert len(btc_loaded) == 1
    assert btc_loaded[0].buy_price == Decimal("60000.00")
    assert len(eth_loaded) == 1
    assert eth_loaded[0].buy_price == Decimal("2500.00")

    # Test filtering active orders by symbol
    ord_btc = Order(
        id="ord-btc-1",
        symbol="BTC/USDT",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        price=Decimal("60000.00"),
        amount=Decimal("0.001"),
        status=OrderStatus.OPEN,
    )
    ord_eth = Order(
        id="ord-eth-1",
        symbol="ETH/USDT",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        price=Decimal("2500.00"),
        amount=Decimal("0.020"),
        status=OrderStatus.OPEN,
    )
    storage.save_order(ord_btc)
    storage.save_order(ord_eth)

    btc_orders = storage.load_active_orders("BTC/USDT")
    assert len(btc_orders) == 1
    assert "ord-btc-1" in btc_orders

    eth_orders = storage.load_active_orders("ETH/USDT")
    assert len(eth_orders) == 1
    assert "ord-eth-1" in eth_orders


def test_equity_snapshots(storage: StorageService) -> None:
    """Verify persisting and querying historical equity snapshots."""
    assert len(storage.load_equity_history()) == 0

    snap1 = EquitySnapshot(
        timestamp="10:00:00",
        total_equity_usd=Decimal("100.00"),
        realized_pnl=Decimal("0.00"),
        free_usdt=Decimal("100.00"),
    )
    snap2 = EquitySnapshot(
        timestamp="10:05:00",
        total_equity_usd=Decimal("102.50"),
        realized_pnl=Decimal("2.50"),
        free_usdt=Decimal("52.50"),
    )
    storage.save_equity_snapshot(snap1)
    storage.save_equity_snapshot(snap2)

    history = storage.load_equity_history(limit=10)
    assert len(history) == 2
    assert history[0].timestamp == "10:00:00"
    assert history[0].total_equity_usd == Decimal("100.00")
    assert history[1].timestamp == "10:05:00"
    assert history[1].total_equity_usd == Decimal("102.50")
    assert history[1].realized_pnl == Decimal("2.50")

    storage.clear_equity_history()
    assert len(storage.load_equity_history()) == 0


def test_load_equity_history_returns_latest_chronological(
    storage: StorageService,
) -> None:
    """Verify load_equity_history returns the latest entries in order."""
    for i in range(10):
        storage.save_equity_snapshot(
            EquitySnapshot(
                timestamp=f"10:0{i}:00",
                total_equity_usd=Decimal(str(100 + i)),
                realized_pnl=Decimal("0.00"),
                free_usdt=Decimal("100.00"),
            )
        )

    # When querying with limit=3, it should return the 3 newest snapshots
    # (i=7, 8, 9) ordered chronologically ASC
    recent = storage.load_equity_history(limit=3)
    assert len(recent) == 3
    assert recent[0].timestamp == "10:07:00"
    assert recent[0].total_equity_usd == Decimal("107")
    assert recent[1].timestamp == "10:08:00"
    assert recent[1].total_equity_usd == Decimal("108")
    assert recent[2].timestamp == "10:09:00"
    assert recent[2].total_equity_usd == Decimal("109")


def test_trade_history_with_symbols(storage: StorageService) -> None:
    """Verify recording and filtering trade history by symbol."""
    tr_ltc = {
        "timestamp": "2026-09-28T10:00:00Z",
        "symbol": "LTC/USDT",
        "buy_price": "65.00",
        "sell_price": "67.00",
        "amount": "1.0",
        "pnl": "2.00",
        "fee": "0.10",
    }
    tr_btc = {
        "timestamp": "2026-09-28T10:01:00Z",
        "symbol": "BTC/USDT",
        "buy_price": "60000.00",
        "sell_price": "61000.00",
        "amount": "0.001",
        "pnl": "1.00",
        "fee": "0.05",
    }
    storage.record_trade(tr_ltc)
    storage.record_trade(tr_btc)

    all_trades = storage.load_trade_history()
    assert len(all_trades) == 2

    ltc_trades = storage.load_trade_history("LTC/USDT")
    assert len(ltc_trades) == 1
    assert ltc_trades[0]["symbol"] == "LTC/USDT"
    assert ltc_trades[0]["pnl"] == "2.00"

    btc_trades = storage.load_trade_history("BTC/USDT")
    assert len(btc_trades) == 1
    assert btc_trades[0]["symbol"] == "BTC/USDT"


def test_multi_symbol_grid_levels_and_migration(tmp_path: Path) -> None:
    """Verify legacy table migration and multi-symbol coexistence."""
    import sqlite3

    db_file = tmp_path / "legacy.db"
    audit_file = tmp_path / "legacy_audit.jsonl"

    conn = sqlite3.connect(str(db_file))
    conn.execute(
        """
        CREATE TABLE grid_levels (
            idx INTEGER PRIMARY KEY,
            buy_price TEXT NOT NULL,
            sell_price TEXT NOT NULL,
            qty TEXT NOT NULL,
            active_order_id TEXT
        )
        """
    )
    conn.execute(
        """
        INSERT INTO grid_levels (
            idx, buy_price, sell_price, qty, active_order_id
        ) VALUES (0, '65.00', '70.00', '0.200', 'order-1')
        """
    )
    conn.commit()
    conn.close()

    settings = Settings(
        DB_PATH=str(db_file),
        AUDIT_LOG_PATH=str(audit_file),
    )
    migrated_storage = StorageService(settings=settings)

    ltc_levels = migrated_storage.load_grid_levels("LTC/USDT")
    assert len(ltc_levels) == 1
    assert ltc_levels[0].index == 0
    assert ltc_levels[0].buy_price == Decimal("65.00")

    btc_levels = [
        GridLevel(
            index=0,
            symbol="BTC/USDT",
            buy_price=Decimal("60000.00"),
            sell_price=Decimal("65000.00"),
            qty=Decimal("0.001"),
            active_order_id="btc-order-1",
        )
    ]
    migrated_storage.save_grid_levels(btc_levels, "BTC/USDT")

    loaded_btc = migrated_storage.load_grid_levels("BTC/USDT")
    assert len(loaded_btc) == 1
    assert loaded_btc[0].index == 0
    assert loaded_btc[0].buy_price == Decimal("60000.00")

    all_levels = migrated_storage.load_grid_levels()
    assert len(all_levels) == 2


def test_dynamic_config_persistence(storage: StorageService) -> None:
    """Test retrieving, seeding default, and saving dynamic config in DB."""
    # First access seeds defaults
    cfg = storage.get_dynamic_config()
    assert isinstance(cfg, DynamicConfig)
    assert cfg.max_capital_usd is None
    assert cfg.max_active_coins == 2

    # Update and save
    cfg.max_capital_usd = Decimal("200.00")
    cfg.max_active_coins = 4
    cfg.grid_num_levels = 8
    storage.save_dynamic_config(cfg)

    # Reload from fresh query
    reloaded = storage.get_dynamic_config()
    assert reloaded.max_capital_usd == Decimal("200.00")
    assert reloaded.max_active_coins == 4
    assert reloaded.grid_num_levels == 8


def test_dynamic_config_corrupted_json(storage: StorageService) -> None:
    """Test get_dynamic_config fallback when JSON in DB is corrupted."""
    with storage._get_connection() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO bot_config (id, config_json, updated_at)
            VALUES (1, 'invalid-json-{', datetime('now'))
            """
        )
        conn.commit()

    cfg = storage.get_dynamic_config()
    assert isinstance(cfg, DynamicConfig)
    assert cfg.max_capital_usd is None


def test_get_total_realized_pnl(storage: StorageService) -> None:
    """Verify strict Decimal summation of realized PnL from trade_history."""
    assert storage.get_total_realized_pnl() == Decimal("0.00")
    assert storage.get_total_realized_pnl("BTC/USDT") == Decimal("0.00")

    storage.record_trade(
        {
            "timestamp": "2026-10-01T10:00:00Z",
            "symbol": "BTC/USDT",
            "buy_price": "60000.00",
            "sell_price": "60100.00",
            "amount": "0.001",
            "pnl": "0.10",
            "fee": "0.01",
        }
    )
    storage.record_trade(
        {
            "timestamp": "2026-10-01T11:00:00Z",
            "symbol": "BTC/USDT",
            "buy_price": "60000.00",
            "sell_price": "60200.00",
            "amount": "0.001",
            "pnl": "0.20",
            "fee": "0.01",
        }
    )
    storage.record_trade(
        {
            "timestamp": "2026-10-01T12:00:00Z",
            "symbol": "ETH/USDT",
            "buy_price": "2000.00",
            "sell_price": "1995.00",
            "amount": "0.01",
            "pnl": "-0.05",
            "fee": "0.01",
        }
    )

    assert storage.get_total_realized_pnl("BTC/USDT") == Decimal("0.30")
    assert storage.get_total_realized_pnl("ETH/USDT") == Decimal("-0.05")
    assert storage.get_total_realized_pnl() == Decimal("0.25")
