"""LLM-обёртка SEO-движка поверх scripts/ai/llm.py — той же основы, что у announce/dictionary.

Провайдеры: OpenRouter (OpenAI-совместимый) и Google Gemini, выбор через LLM_PROVIDER/GEMINI_API_KEY/
OPENROUTER_API_KEY (см. scripts/ai/llm.py::Client.from_env). Без ключей клиент недоступен — модули
движка обязаны это переживать: seo.generate уходит в шаблонный режим, остальным LLM не нужен.
"""

import logging
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

try:  # прямой импорт из репозитория; seo всегда живёт рядом со scripts/
    from scripts.ai.llm import Client as _LLMClient  # noqa: N811
    from scripts.ai.llm import LLMError, QuotaExhausted
except ImportError as e:  # pragma: no cover
    _LLMClient = None  # type: ignore[assignment]
    LLMError = type("LLMError", (RuntimeError,), {})  # type: ignore[assignment,misc]
    QuotaExhausted = type("QuotaExhausted", (LLMError,), {})  # type: ignore[assignment,misc]
    _IMPORT_ERROR = e


def available() -> bool:
    """Есть ли LLM и ключи в окружении (не поднимая соединения)."""
    if _LLMClient is None:
        logger.debug("scripts.ai.llm недоступен: %s", _IMPORT_ERROR)
        return False
    import os

    return bool(
        os.environ.get("GEMINI_API_KEY", "").strip() or os.environ.get("OPENROUTER_API_KEY", "").strip()
    )


def client():
    """Готовый клиент (с fallback'ом по from_env) или None без ключей — вызывающий решает сам."""
    if not available():
        return None
    return _LLMClient.from_env()


def complete_json(
    cl,
    system: str,
    user: str,
    check: Callable[[Any], list[str]],
    *,
    max_tokens: int = 4096,
) -> Any:
    """JSON-ответ с проверкой; повтор — одна попытка (бесплатный лимит дорог, см. scripts/ai/llm.py)."""
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    return cl.json(messages, check, max_tokens=max_tokens, retries=1)
