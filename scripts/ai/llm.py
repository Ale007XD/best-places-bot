"""Тонкий клиент OpenRouter (OpenAI-совместимый API) под бесплатные модели.

Правила, из-за которых клиент устроен именно так:
  • Бесплатный тариф OpenRouter — 20 запросов/мин и 50/сутки на аккаунт (1000/сутки после $10
    кредитов), неудачные попытки тоже считаются → мало попыток: по одной на модель из цепочки.
  • Идентификаторы бесплатных моделей (":free") появляются и исчезают, поэтому цепочка задаётся
    OPENROUTER_MODELS (через запятую); если пусто — берётся из каталога /models: бесплатные
    (цена 0) с контекстом ≥ 16k.
  • Бесплатные endpoint'ы могут логировать запросы и обучаться на них: в промпты кладём только
    содержимое репозитория (заметки релиза, словарь, строки локалей), НИКОГДА данные пользователей.
  • Ответ — только текст; JSON просим в промпте и разбираем сами (response_format поддерживают не все).
"""

import json
import os
import re
import time
from collections.abc import Callable
from typing import Any

import httpx

BASE_URL = "https://openrouter.ai/api/v1"
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
MIN_CONTEXT = 16_000
MAX_MODELS = 4
_GEMINI_SKIP = ("image", "tts", "audio", "live", "computer-use", "embedding", "aqa", "vision", "customtools")


class LLMError(Exception):
    """Не удалось получить пригодный ответ."""


class QuotaExhausted(LLMError):
    """Суточный лимит бесплатных запросов исчерпан — повторять сегодня бессмысленно."""


def free_models(catalog: dict[str, Any], limit: int = MAX_MODELS) -> list[str]:
    """Бесплатные модели каталога OpenRouter (id с «:free», цена 0), по убыванию контекста."""
    found = []
    for m in catalog.get("data", []):
        mid = str(m.get("id", ""))
        pricing = m.get("pricing") or {}
        free = str(pricing.get("prompt")) == "0" and str(pricing.get("completion")) == "0"
        if (
            mid.endswith(":free")
            and "toolcall" not in mid.lower()
            and free
            and int(m.get("context_length") or 0) >= MIN_CONTEXT
        ):
            found.append((int(m["context_length"]), mid))
    return [mid for _ctx, mid in sorted(found, reverse=True)[:limit]]


def gemini_models(catalog: dict[str, Any], limit: int = MAX_MODELS) -> list[str]:
    """Текстовые Gemini Flash-модели из GET /v1beta/models (свежие версии, чередуя flash и flash-lite)."""
    flash: list[tuple[tuple[int, ...], int, int, str]] = []
    lite: list[tuple[tuple[int, ...], int, int, str]] = []
    for m in catalog.get("models", []):
        methods = m.get("supportedGenerationMethods") or []
        if "generateContent" not in methods:
            continue
        mid = str(m.get("name", "")).removeprefix("models/").strip()
        low = mid.lower()
        if not low.startswith("gemini-") or "flash" not in low:
            continue
        if any(bad in low for bad in _GEMINI_SKIP):
            continue
        ver_match = re.match(r"gemini-(\d+)(?:\.(\d+))?", low)
        ver = (int(ver_match.group(1)), int(ver_match.group(2) or 0)) if ver_match else (0, 0)
        is_stable = 0 if ("preview" in low or "exp" in low) else 1
        is_alias = 1 if ("latest" in low or not re.search(r"-\d{2}-\d{4}$|-\d{3}$", low)) else 0
        bucket = lite if "lite" in low else flash
        bucket.append((ver, is_stable, is_alias, mid))
    flash.sort(reverse=True)
    lite.sort(reverse=True)
    out: list[str] = []
    fi = li = 0
    while len(out) < limit and (fi < len(flash) or li < len(lite)):
        if fi < len(flash):
            out.append(flash[fi][3])
            fi += 1
        if len(out) < limit and li < len(lite):
            out.append(lite[li][3])
            li += 1
    return out


def extract_json(text: str) -> Any:
    """JSON из ответа модели: снимает ```-ограждения и берёт первый сбалансированный объект/массив."""
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.MULTILINE)
    for start, ch in enumerate(cleaned):
        if ch not in "{[":
            continue
        depth, in_str, esc = 0, False, False
        for end in range(start, len(cleaned)):
            c = cleaned[end]
            if in_str:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    in_str = False
                continue
            if c == '"':
                in_str = True
            elif c in "{[":
                depth += 1
            elif c in "}]":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(cleaned[start : end + 1])
                    except ValueError:
                        break
    raise ValueError("в ответе нет корректного JSON")


def _messages_for_model(model: str, messages: list[dict[str, str]]) -> list[dict[str, str]]:
    """Модели Gemma в Google AI Studio через OpenRouter отклоняют role='system' (HTTP 400).

    Склеиваем system-инструкции в начало первого user-сообщения — без лишнего запроса."""
    if "gemma" not in model.lower():
        return messages
    sys_parts = [m["content"].strip() for m in messages if m.get("role") == "system" and m.get("content")]
    rest = [dict(m) for m in messages if m.get("role") != "system"]
    if not sys_parts:
        return messages
    prefix = "\n\n".join(sys_parts)
    if rest and rest[0].get("role") == "user":
        rest[0]["content"] = f"{prefix}\n\n{rest[0]['content']}"
        return rest
    return [{"role": "user", "content": prefix}, *rest]


def _extract_content(payload: Any) -> tuple[str, str]:
    """Достаёт текст ответа (поддерживает и str, и список частей) + причину пустоты, если есть."""
    try:
        choice = payload["choices"][0]
        msg = choice.get("message") or {}
        raw = msg.get("content")
    except (KeyError, IndexError, TypeError, AttributeError):
        return "", "некорректный ответ"
    if isinstance(raw, str):
        text = raw
    elif isinstance(raw, list):
        text = "".join(p.get("text", "") for p in raw if isinstance(p, dict) and isinstance(p.get("text"), str))
    else:
        text = ""
    if text.strip():
        return text, ""
    if msg.get("reasoning") or choice.get("finish_reason") == "length":
        return "", "пустой content (reasoning/length)"
    return "", "пустой ответ"


def _error_detail(r: httpx.Response) -> str:
    try:
        err = r.json().get("error") or {}
        msg = err.get("message") if isinstance(err, dict) else str(err)
        if msg:
            return f"HTTP {r.status_code}: {str(msg).strip()[:100]}"
    except ValueError:
        pass
    return f"HTTP {r.status_code}"


def _gemini_payload(
    messages: list[dict[str, str]],
    *,
    max_tokens: int,
    temperature: float,
    json_mode: bool,
    web_search: bool = False,
) -> dict[str, Any]:
    """Конвертирует OpenAI-формат messages в тело запроса Gemini generateContent."""
    sys_parts = [m["content"].strip() for m in messages if m.get("role") == "system" and m.get("content")]
    contents: list[dict[str, Any]] = []
    for m in messages:
        role = m.get("role")
        if role == "system":
            continue
        gem_role = "model" if role == "assistant" else "user"
        contents.append({"role": gem_role, "parts": [{"text": str(m.get("content", ""))}]})
    if not contents:
        contents = [{"role": "user", "parts": [{"text": ""}]}]
    gen_cfg: dict[str, Any] = {"maxOutputTokens": max_tokens, "temperature": temperature}
    # Gemini API на части моделей не допускает одновременное responseMimeType=application/json
    # и tools=[google_search]; при web_search разбираем JSON через extract_json.
    if json_mode and not web_search:
        gen_cfg["responseMimeType"] = "application/json"
    body: dict[str, Any] = {"contents": contents, "generationConfig": gen_cfg}
    if sys_parts:
        body["systemInstruction"] = {"parts": [{"text": "\n\n".join(sys_parts)}]}
    if web_search:
        body["tools"] = [{"google_search": {}}]
    return body


def _extract_gemini_content(payload: Any) -> tuple[str, str]:
    try:
        cand = payload["candidates"][0]
        parts = (cand.get("content") or {}).get("parts") or []
    except (KeyError, IndexError, TypeError, AttributeError):
        return "", "некорректный ответ"
    text = "".join(str(p.get("text", "")) for p in parts if isinstance(p, dict) and not p.get("thought"))
    if text.strip():
        return text, ""
    reason = str(cand.get("finishReason") or "")
    if reason == "MAX_TOKENS":
        return "", "пустой content (MAX_TOKENS)"
    return "", f"пустой ответ ({reason})" if reason else "пустой ответ"


def _extract_gemini_grounding_urls(payload: Any) -> list[str]:
    """Извлекает реальные URL из groundingMetadata.groundingChunks (Google Search grounding)."""
    try:
        chunks = (payload["candidates"][0].get("groundingMetadata") or {}).get("groundingChunks") or []
    except (KeyError, IndexError, TypeError, AttributeError):
        return []
    urls: list[str] = []
    seen: set[str] = set()
    for ch in chunks:
        uri = str(((ch or {}).get("web") or {}).get("uri") or "").strip()
        if uri.startswith(("http://", "https://")) and uri not in seen:
            seen.add(uri)
            urls.append(uri)
    return urls


class _BaseClient:
    requests: int = 0
    last_grounding_urls: list[str] = []
    last_model: str = ""
    last_primary_error: str = ""

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 4096,
        temperature: float = 0.2,
        json_mode: bool = False,
        web_search: bool = False,
    ) -> str:
        raise NotImplementedError

    def json(
        self,
        messages: list[dict[str, str]],
        check: Callable[[Any], list[str]],
        *,
        max_tokens: int = 4096,
        retries: int = 1,
        web_search: bool = False,
    ) -> Any:
        """JSON-ответ, прошедший check (возвращает список ошибок). При ошибках просит исправить —
        не чаще `retries` раз (каждая попытка тратит суточный лимит)."""
        msgs = list(messages)
        problems: list[str] = []
        for _ in range(retries + 1):
            text = self.complete(msgs, max_tokens=max_tokens, json_mode=True, web_search=web_search)
            try:
                data = extract_json(text)
            except ValueError as e:
                problems = [str(e)]
            else:
                problems = check(data)
                if not problems:
                    return data
            msgs = [
                *messages,
                {"role": "assistant", "content": text[:4000]},
                {
                    "role": "user",
                    "content": "Ответ не принят: "
                    + "; ".join(problems[:6])
                    + ". Верни исправленный JSON целиком, без пояснений.",
                },
            ]
        model_tag = f" [model: {self.last_model}]" if getattr(self, "last_model", "") else ""
        preview = " ".join((text or "").split())[:200]
        tail = f" | ответ: {preview}" if preview else ""
        raise LLMError("ответ не прошёл проверку: " + "; ".join(problems[:6]) + model_tag + tail)


class GeminiClient(_BaseClient):
    """Прямой клиент Google Gemini API (AI Studio) — ключ в заголовке x-goog-api-key,
    нативный JSON-режим (`responseMimeType: application/json`), цепочка запасных моделей."""

    def __init__(
        self,
        api_key: str,
        models: list[str] | None = None,
        http: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        base_url: str = GEMINI_BASE_URL,
    ):
        if not api_key:
            raise LLMError("не задан GEMINI_API_KEY")
        self._http = http or httpx.Client(timeout=120)
        self._sleep = sleep
        self._base_url = base_url.rstrip("/")
        self._headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
        self.models = models or self._discover()
        self.requests = 0
        self.last_grounding_urls: list[str] = []

    def _discover(self) -> list[str]:
        try:
            r = self._http.get(f"{self._base_url}/models", headers={"x-goog-api-key": self._headers["x-goog-api-key"]})
            r.raise_for_status()
            models = gemini_models(r.json())
        except (httpx.HTTPError, ValueError) as e:
            raise LLMError(f"Gemini /models недоступен ({type(e).__name__}); задайте GEMINI_MODELS") from e
        if not models:
            raise LLMError("в каталоге Gemini нет подходящих Flash-моделей; задайте GEMINI_MODELS")
        return models

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 4096,
        temperature: float = 0.2,
        json_mode: bool = False,
        web_search: bool = False,
    ) -> str:
        errors: list[str] = []
        self.last_grounding_urls = []
        body = _gemini_payload(
            messages, max_tokens=max_tokens, temperature=temperature, json_mode=json_mode, web_search=web_search
        )
        for model in self.models:
            self.requests += 1
            url = f"{self._base_url}/models/{model}:generateContent"
            try:
                r = self._http.post(url, headers=self._headers, json=body)
            except httpx.HTTPError as e:
                errors.append(f"gemini/{model}: {type(e).__name__}")
                continue
            if r.status_code == 429:
                low = r.text.lower()
                if "perday" in low or "per-day" in low or "per day" in low or "daily" in low:
                    raise QuotaExhausted(f"gemini/{model}: суточный лимит запросов")
                errors.append(f"gemini/{model}: {_error_detail(r)}")
                self._sleep(2)
                continue
            if r.status_code in (401, 403):
                raise LLMError(f"Gemini отказал ({r.status_code}): проверьте GEMINI_API_KEY и права")
            if r.status_code >= 400:
                errors.append(f"gemini/{model}: {_error_detail(r)}")
                continue
            try:
                data = r.json()
            except ValueError:
                errors.append(f"gemini/{model}: не JSON")
                continue
            text, reason = _extract_gemini_content(data)
            if text.strip():
                self.last_grounding_urls = _extract_gemini_grounding_urls(data)
                self.last_model = f"gemini/{model}"
                return text
            errors.append(f"gemini/{model}: {reason}")
        raise LLMError(f"Gemini: ни одна модель не ответила ({'; '.join(errors) or 'нет моделей'})")


class FallbackClient(_BaseClient):
    """Основной клиент + запасной (например, Gemini → OpenRouter) при ошибке или квоте."""

    def __init__(self, primary: _BaseClient, fallback: _BaseClient):
        self.primary = primary
        self.fallback = fallback
        self.last_grounding_urls: list[str] = []
        self.last_model: str = ""
        self.last_primary_error: str = ""

    @property
    def requests(self) -> int:
        return self.primary.requests + self.fallback.requests

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 4096,
        temperature: float = 0.2,
        json_mode: bool = False,
        web_search: bool = False,
    ) -> str:
        self.last_grounding_urls = []
        self.last_model = ""
        self.last_primary_error = ""
        try:
            out = self.primary.complete(
                messages, max_tokens=max_tokens, temperature=temperature, json_mode=json_mode, web_search=web_search
            )
            self.last_grounding_urls = list(self.primary.last_grounding_urls)
            self.last_model = self.primary.last_model
            return out
        except LLMError as primary_err:
            self.last_primary_error = str(primary_err)
            try:
                out = self.fallback.complete(
                    messages,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    json_mode=json_mode,
                    web_search=web_search,
                )
                self.last_grounding_urls = list(self.fallback.last_grounding_urls)
                self.last_model = self.fallback.last_model
                return out
            except QuotaExhausted:
                if isinstance(primary_err, QuotaExhausted):
                    raise
                raise LLMError(f"{primary_err}; fallback: квота исчерпана") from primary_err
            except LLMError as fb_err:
                raise LLMError(f"{primary_err}; fallback: {fb_err}") from fb_err


class Client(_BaseClient):
    """Клиент OpenRouter; `Client.from_env()` выбирает провайдер по LLM_PROVIDER (auto|gemini|openrouter)."""

    def __init__(
        self,
        api_key: str,
        models: list[str] | None = None,
        http: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        referer: str = "https://github.com/Ale007XD/best-places-bot",
    ):
        if not api_key:
            raise LLMError("не задан OPENROUTER_API_KEY")
        self._http = http or httpx.Client(timeout=120)
        self._sleep = sleep
        self._headers = {
            "Authorization": f"Bearer {api_key}",
            "HTTP-Referer": referer,
            "X-Title": "NearbyNinja automation",
        }
        self.models = models or self._discover()
        self.requests = 0  # сколько запросов потрачено (для лога: бюджет суток ограничен)

    @classmethod
    def from_env(cls, **kw: Any) -> _BaseClient:
        provider = (os.environ.get("LLM_PROVIDER") or "auto").strip().lower()
        gem_key = os.environ.get("GEMINI_API_KEY", "").strip()
        gem_models = [m.strip() for m in os.environ.get("GEMINI_MODELS", "").split(",") if m.strip()]
        or_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
        or_models = [m.strip() for m in os.environ.get("OPENROUTER_MODELS", "").split(",") if m.strip()]

        if provider == "openrouter":
            return cls(or_key, or_models or None, **kw)
        if provider == "gemini":
            primary = GeminiClient(gem_key, gem_models or None, **kw)
            if or_key:
                return FallbackClient(primary, cls(or_key, or_models or None, **kw))
            return primary
        if provider != "auto":
            raise LLMError(f"неизвестный LLM_PROVIDER={provider!r} (допустимо: auto, gemini, openrouter)")

        # auto: приоритет Gemini, OpenRouter — запасной (если оба ключа заданы)
        if gem_key:
            primary = GeminiClient(gem_key, gem_models or None, **kw)
            if or_key:
                return FallbackClient(primary, cls(or_key, or_models or None, **kw))
            return primary
        if or_key:
            return cls(or_key, or_models or None, **kw)
        raise LLMError("не задан ни GEMINI_API_KEY, ни OPENROUTER_API_KEY")

    def _discover(self) -> list[str]:
        r = self._http.get(f"{BASE_URL}/models", headers=self._headers)
        r.raise_for_status()
        models = free_models(r.json())
        if not models:
            raise LLMError("в каталоге OpenRouter нет подходящих бесплатных моделей; задайте OPENROUTER_MODELS")
        return models

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 4096,
        temperature: float = 0.2,
        json_mode: bool = False,
        web_search: bool = False,
    ) -> str:
        """Текст ответа первой модели цепочки, которая ответила; остальные — запасные."""
        del (
            json_mode,
            web_search,
        )  # OpenRouter free-модели не поддерживают response_format/grounding — разбираем extract_json
        errors: list[str] = []
        self.last_model = ""
        for model in self.models:
            self.requests += 1
            payload_msgs = _messages_for_model(model, messages)
            try:
                r = self._http.post(
                    f"{BASE_URL}/chat/completions",
                    headers=self._headers,
                    json={
                        "model": model,
                        "messages": payload_msgs,
                        "max_tokens": max_tokens,
                        "temperature": temperature,
                        "reasoning": {"effort": "low"},
                    },
                )
            except httpx.HTTPError as e:
                errors.append(f"{model}: {type(e).__name__}")
                continue
            if r.status_code == 429:
                body = r.text.lower()
                if "per-day" in body or "per day" in body or "daily" in body:
                    raise QuotaExhausted(f"{model}: суточный лимит бесплатных запросов")
                errors.append(f"{model}: 429")
                self._sleep(3)
                continue
            if r.status_code in (401, 402, 403):
                raise LLMError(f"OpenRouter отказал ({r.status_code}): проверьте ключ и лимиты")
            if r.status_code >= 400:
                errors.append(f"{model}: {_error_detail(r)}")
                continue
            try:
                data = r.json()
            except ValueError:
                errors.append(f"{model}: не JSON")
                continue
            text, reason = _extract_content(data)
            if text.strip():
                self.last_model = f"openrouter/{model}"
                return text
            errors.append(f"{model}: {reason}")
        raise LLMError(f"ни одна модель не ответила ({'; '.join(errors) or 'нет моделей'})")
