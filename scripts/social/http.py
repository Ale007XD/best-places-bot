"""Лёгкий HTTP-слой на стандартной библиотеке Python (urllib) с подменяемым transport для тестов.

Не требует httpx/aiogram/redis: пакет scripts.social запускается в CI и в social-post.yml
с единственной внешней зависимостью Pillow.
"""

from __future__ import annotations

import json
import secrets
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

USER_AGENT = "NearbyNinjaBot/1.0 (https://nearbyninja.top; social autopost)"


class HttpError(RuntimeError):
    """Ошибка транспортного уровня (сеть, DNS, таймаут)."""


@dataclass(frozen=True)
class Response:
    status_code: int
    body: bytes
    headers: dict[str, str]

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))


Transport = Callable[..., Response]


def sanitize_secret(text: str, *secrets_to_hide: str) -> str:
    """Скрывает токены и секреты в текстах ошибок и логах."""
    out = str(text)
    for val in secrets_to_hide:
        if val:
            out = out.replace(val, "[REDACTED]")
    return out


def _strip_query(url: str) -> str:
    """Убирает query-параметры из URL при логировании ошибок (там может быть access_token)."""
    parts = urllib.parse.urlsplit(url)
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def encode_multipart(
    fields: dict[str, str],
    files: dict[str, tuple[str, bytes, str]],
) -> tuple[bytes, str]:
    """Кодирует multipart/form-data.

    files: {field_name: (filename, content_bytes, content_type)}.
    Возвращает (body_bytes, content_type_header).
    """
    boundary = f"----NearbyNinja{secrets.token_hex(16)}"
    chunks: list[bytes] = []
    for name, value in fields.items():
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
        chunks.append(str(value).encode("utf-8"))
        chunks.append(b"\r\n")
    for name, (filename, content, content_type) in files.items():
        safe_name = filename.replace('"', "_")
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(
            f'Content-Disposition: form-data; name="{name}"; filename="{safe_name}"\r\n'.encode()
        )
        chunks.append(f"Content-Type: {content_type}\r\n\r\n".encode("ascii"))
        chunks.append(content)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("ascii"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def urllib_transport(
    method: str,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    data: dict[str, Any] | None = None,
    json_body: Any | None = None,
    files: dict[str, tuple[str, bytes, str]] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
) -> Response:
    """Выполняет HTTP-запрос через urllib.request; HTTP-ошибки возвращает как Response."""
    full_url = url
    if params:
        encoded = urllib.parse.urlencode(
            {k: str(v) for k, v in params.items() if v is not None},
            doseq=False,
        )
        sep = "&" if "?" in full_url else "?"
        full_url = f"{full_url}{sep}{encoded}"

    req_headers = {"User-Agent": USER_AGENT}
    if headers:
        req_headers.update(headers)

    body: bytes | None = None
    if files is not None:
        fields = {k: str(v) for k, v in (data or {}).items() if v is not None}
        body, content_type = encode_multipart(fields, files)
        req_headers["Content-Type"] = content_type
    elif json_body is not None:
        body = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        req_headers["Content-Type"] = "application/json; charset=utf-8"
    elif data is not None:
        body = urllib.parse.urlencode(
            {k: str(v) for k, v in data.items() if v is not None},
            doseq=False,
        ).encode("utf-8")
        req_headers["Content-Type"] = "application/x-www-form-urlencoded; charset=utf-8"

    req = urllib.request.Request(full_url, data=body, headers=req_headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw_headers = {k.lower(): v for k, v in resp.headers.items()}
            return Response(resp.status, resp.read(), raw_headers)
    except urllib.error.HTTPError as exc:
        raw_headers = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
        err_body = exc.read() if exc.fp is not None else b""
        return Response(exc.code, err_body, raw_headers)
    except (urllib.error.URLError, OSError) as exc:
        raise HttpError(f"{method.upper()} {_strip_query(url)}: {exc}") from exc
