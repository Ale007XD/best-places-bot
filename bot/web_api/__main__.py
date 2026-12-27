"""Точка входа uvicorn для публичного Web API (без сырого access-лога с query string)."""

import uvicorn

from bot.config import settings


def main() -> None:
    uvicorn.run(
        "bot.web_api.app:create_app",
        factory=True,
        host=settings.WEB_API_HOST,
        port=settings.WEB_API_PORT,
        access_log=False,
    )


if __name__ == "__main__":
    main()
