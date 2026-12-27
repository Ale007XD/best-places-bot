"""Публичный read-only HTTP API для веб-поиска на страницах гайдов."""


def create_app(redis_conn=None):
    """Фабрика FastAPI-приложения (ленивый импорт для лёгкой загрузки пакета)."""
    from bot.web_api.app import create_app as _create_app

    return _create_app(redis_conn=redis_conn)


__all__ = ["create_app"]
