"""Dependency injection providers for FastAPI endpoints."""

from financial_bot.config import Settings, get_settings
from financial_bot.services.evaluator import AssetEvaluatorService
from financial_bot.services.exchange import ExchangeService
from financial_bot.services.portfolio import PortfolioManagerService
from financial_bot.services.sentiment import SentimentService
from financial_bot.services.storage import StorageService
from financial_bot.services.strategy import GridStrategyService

_settings: Settings | None = None
_exchange_service: ExchangeService | None = None
_sentiment_service: SentimentService | None = None
_storage_service: StorageService | None = None
_strategy_service: GridStrategyService | None = None
_evaluator_service: AssetEvaluatorService | None = None
_portfolio_service: PortfolioManagerService | None = None


def setup_dependencies(
    settings: Settings,
    exchange_service: ExchangeService,
    sentiment_service: SentimentService,
    strategy_service: GridStrategyService,
    storage_service: StorageService | None = None,
    evaluator_service: AssetEvaluatorService | None = None,
    portfolio_service: PortfolioManagerService | None = None,
) -> None:
    """Initialize global service singletons for dependency injection."""
    global _settings, _exchange_service, _sentiment_service
    global _storage_service, _strategy_service
    global _evaluator_service, _portfolio_service
    _settings = settings
    _exchange_service = exchange_service
    _sentiment_service = sentiment_service
    _storage_service = storage_service
    _strategy_service = strategy_service
    _evaluator_service = evaluator_service
    _portfolio_service = portfolio_service


def get_app_settings() -> Settings:
    """Provide application settings dependency."""
    global _settings
    if _settings is None:
        _settings = get_settings()
    return _settings


def get_storage() -> StorageService:
    """Provide persistent storage service dependency."""
    global _storage_service
    if _storage_service is None:
        settings = get_app_settings()
        _storage_service = StorageService(settings=settings)
    return _storage_service


def get_exchange() -> ExchangeService:
    """Provide exchange service dependency."""
    global _exchange_service
    if _exchange_service is None:
        settings = get_app_settings()
        _exchange_service = ExchangeService(settings=settings)
    return _exchange_service


def get_sentiment() -> SentimentService:
    """Provide sentiment service dependency."""
    global _sentiment_service
    if _sentiment_service is None:
        settings = get_app_settings()
        storage = get_storage()
        _sentiment_service = SentimentService(
            settings=settings, storage=storage
        )
    return _sentiment_service


def get_strategy() -> GridStrategyService:
    """Provide grid strategy service dependency."""
    global _strategy_service
    if _strategy_service is None:
        settings = get_app_settings()
        exchange = get_exchange()
        sentiment = get_sentiment()
        storage = get_storage()
        _strategy_service = GridStrategyService(
            settings=settings,
            exchange=exchange,
            sentiment_service=sentiment,
            storage=storage,
        )
    return _strategy_service


def get_evaluator() -> AssetEvaluatorService:
    """Provide multi-asset evaluation service dependency."""
    global _evaluator_service
    if _evaluator_service is None:
        settings = get_app_settings()
        exchange = get_exchange()
        sentiment = get_sentiment()
        storage = get_storage()
        _evaluator_service = AssetEvaluatorService(
            settings=settings,
            exchange=exchange,
            sentiment_service=sentiment,
            storage=storage,
        )
    return _evaluator_service


def get_portfolio() -> PortfolioManagerService:
    """Provide portfolio orchestration manager dependency."""
    global _portfolio_service
    if _portfolio_service is None:
        settings = get_app_settings()
        exchange = get_exchange()
        sentiment = get_sentiment()
        evaluator = get_evaluator()
        storage = get_storage()
        _portfolio_service = PortfolioManagerService(
            settings=settings,
            exchange=exchange,
            sentiment_service=sentiment,
            evaluator=evaluator,
            storage=storage,
        )
    return _portfolio_service
