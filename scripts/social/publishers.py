"""Публикаторы для официальных бесплатных API: Threads, Instagram, ВКонтакте и Telegram.

Все секреты передаются явно аргументами и вычищаются из текстов ошибок (sanitize_secret).
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from scripts.social.content import PostBundle
from scripts.social.http import HttpError, Response, Transport, sanitize_secret, urllib_transport

THREADS_HOST = "https://graph.threads.net/v1.0"
THREADS_REFRESH_URL = "https://graph.threads.net/refresh_access_token"
IG_HOST_FMT = "https://graph.facebook.com/{version}"
VK_HOST = "https://api.vk.com/method"
TG_HOST_FMT = "https://api.telegram.org/bot{token}/{method}"

POLL_ATTEMPTS = 10
POLL_DELAY_SEC = 2.0


class SocialPublishError(RuntimeError):
    """Ошибка публикации в соцсеть (безопасна для логов — без секретов)."""


@dataclass(frozen=True)
class PublishResult:
    platform: str
    status: str  # published | preview_sent | dry_run | skipped | error
    post_id: str = ""
    detail: str = ""


def _parse_json(resp: Response, platform: str, *secrets_to_hide: str) -> dict[str, Any]:
    try:
        data = resp.json()
    except ValueError as exc:
        msg = sanitize_secret(resp.text[:300], *secrets_to_hide)
        raise SocialPublishError(f"{platform}: некорректный JSON (HTTP {resp.status_code}): {msg}") from exc
    if not isinstance(data, dict):
        raise SocialPublishError(f"{platform}: неожиданный ответ API (HTTP {resp.status_code})")
    return data


def _meta_error_message(data: dict[str, Any], status_code: int, *secrets_to_hide: str) -> str:
    err = data.get("error")
    if isinstance(err, dict):
        raw = str(err.get("message") or err.get("error_user_msg") or err)
        code = err.get("code")
        msg = f"{raw} (code={code})" if code is not None else raw
    else:
        msg = str(data)[:300]
    return sanitize_secret(f"HTTP {status_code}: {msg}", *secrets_to_hide)


def _require_https_urls(urls: Sequence[str], platform: str, *, max_items: int) -> None:
    if not urls:
        raise SocialPublishError(f"{platform}: нет публичных HTTPS URL слайдов")
    if len(urls) > max_items:
        raise SocialPublishError(f"{platform}: слишком много слайдов ({len(urls)} > {max_items})")
    for url in urls:
        if not str(url).startswith("https://"):
            raise SocialPublishError(f"{platform}: требуется HTTPS URL, получено: {str(url)[:80]}")


def check_public_media_urls(urls: Sequence[str], *, transport: Transport | None = None) -> None:
    """Проверяет, что каждый публичный URL отдаёт 200 OK и Content-Type: image/jpeg."""
    http = transport or urllib_transport
    for url in urls:
        if not str(url).startswith("https://"):
            raise SocialPublishError(f"media URL должен быть HTTPS: {str(url)[:80]}")
        try:
            resp = http("HEAD", url, timeout=20.0)
        except HttpError as exc:
            raise SocialPublishError(f"media URL недоступен: {exc}") from exc
        ctype = resp.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if resp.status_code != 200:
            raise SocialPublishError(f"media URL вернул HTTP {resp.status_code}: {url}")
        if ctype not in ("image/jpeg", "image/jpg"):
            raise SocialPublishError(f"media URL должен отдавать image/jpeg, получено {ctype!r}: {url}")


def _poll_meta_container(
    http: Transport,
    url: str,
    *,
    fields: str,
    status_key: str,
    access_token: str,
    platform: str,
    sleep: Callable[[float], None],
) -> None:
    """Ждёт завершения обработки контейнера Meta (FINISHED)."""
    for attempt in range(POLL_ATTEMPTS):
        resp = http("GET", url, params={"fields": fields, "access_token": access_token}, timeout=30.0)
        data = _parse_json(resp, platform, access_token)
        if resp.status_code != 200 or "error" in data:
            raise SocialPublishError(f"{platform}: {_meta_error_message(data, resp.status_code, access_token)}")
        status = str(data.get(status_key) or "").upper()
        if status in ("FINISHED", "PUBLISHED"):
            return
        if status in ("ERROR", "EXPIRED"):
            detail = sanitize_secret(str(data.get("error_message") or status), access_token)
            raise SocialPublishError(f"{platform}: контейнер в статусе {status}: {detail}")
        if attempt + 1 < POLL_ATTEMPTS:
            sleep(POLL_DELAY_SEC)
    raise SocialPublishError(f"{platform}: контейнер не перешёл в FINISHED за {POLL_ATTEMPTS} попыток")


def publish_threads(
    bundle: PostBundle,
    image_urls: Sequence[str],
    *,
    user_id: str,
    access_token: str,
    transport: Transport | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> PublishResult:
    """Публикует фото или карусель (2..20) в Threads через официальный Threads API."""
    if not user_id or not access_token:
        raise SocialPublishError("threads: не заданы THREADS_USER_ID / THREADS_ACCESS_TOKEN")
    _require_https_urls(image_urls, "threads", max_items=20)
    http = transport or urllib_transport
    base = f"{THREADS_HOST}/{user_id}"

    try:
        if len(image_urls) == 1:
            payload: dict[str, Any] = {
                "media_type": "IMAGE",
                "image_url": image_urls[0],
                "text": bundle.threads_text,
                "access_token": access_token,
            }
            if bundle.threads_topic:
                payload["topic_tag"] = bundle.threads_topic
            if bundle.alt_texts:
                payload["alt_text"] = bundle.alt_texts[0]
            r_parent = http("POST", f"{base}/threads", data=payload, timeout=30.0)
            parent_data = _parse_json(r_parent, "threads", access_token)
            if r_parent.status_code != 200 or "id" not in parent_data:
                raise SocialPublishError(
                    f"threads: {_meta_error_message(parent_data, r_parent.status_code, access_token)}"
                )
            creation_id = str(parent_data["id"])
        else:
            child_ids: list[str] = []
            for idx, url in enumerate(image_urls):
                child_payload: dict[str, Any] = {
                    "media_type": "IMAGE",
                    "image_url": url,
                    "is_carousel_item": "true",
                    "access_token": access_token,
                }
                if idx < len(bundle.alt_texts) and bundle.alt_texts[idx]:
                    child_payload["alt_text"] = bundle.alt_texts[idx]
                r_child = http("POST", f"{base}/threads", data=child_payload, timeout=30.0)
                child_data = _parse_json(r_child, "threads", access_token)
                if r_child.status_code != 200 or "id" not in child_data:
                    raise SocialPublishError(
                        f"threads: {_meta_error_message(child_data, r_child.status_code, access_token)}"
                    )
                child_ids.append(str(child_data["id"]))
                if idx + 1 < len(image_urls):
                    sleep(1.0)

            parent_payload: dict[str, Any] = {
                "media_type": "CAROUSEL",
                "children": ",".join(child_ids),
                "text": bundle.threads_text,
                "access_token": access_token,
            }
            if bundle.threads_topic:
                parent_payload["topic_tag"] = bundle.threads_topic
            r_parent = http("POST", f"{base}/threads", data=parent_payload, timeout=30.0)
            parent_data = _parse_json(r_parent, "threads", access_token)
            if r_parent.status_code != 200 or "id" not in parent_data:
                raise SocialPublishError(
                    f"threads: {_meta_error_message(parent_data, r_parent.status_code, access_token)}"
                )
            creation_id = str(parent_data["id"])

        _poll_meta_container(
            http,
            f"{THREADS_HOST}/{creation_id}",
            fields="status,error_message",
            status_key="status",
            access_token=access_token,
            platform="threads",
            sleep=sleep,
        )

        r_pub = http(
            "POST",
            f"{base}/threads_publish",
            data={"creation_id": creation_id, "access_token": access_token},
            timeout=30.0,
        )
        pub_data = _parse_json(r_pub, "threads", access_token)
        if r_pub.status_code != 200 or "id" not in pub_data:
            raise SocialPublishError(f"threads: {_meta_error_message(pub_data, r_pub.status_code, access_token)}")
        return PublishResult("threads", "published", str(pub_data["id"]))
    except HttpError as exc:
        raise SocialPublishError(f"threads: {sanitize_secret(str(exc), access_token)}") from exc


def refresh_threads_token(
    access_token: str,
    *,
    transport: Transport | None = None,
) -> dict[str, Any]:
    """Продлевает долгосрочный токен Threads ещё на 60 дней."""
    if not access_token:
        raise SocialPublishError("threads: не задан THREADS_ACCESS_TOKEN")
    http = transport or urllib_transport
    try:
        resp = http(
            "GET",
            THREADS_REFRESH_URL,
            params={"grant_type": "th_refresh_token", "access_token": access_token},
            timeout=30.0,
        )
    except HttpError as exc:
        raise SocialPublishError(f"threads refresh: {sanitize_secret(str(exc), access_token)}") from exc
    data = _parse_json(resp, "threads refresh", access_token)
    if resp.status_code != 200 or "access_token" not in data:
        raise SocialPublishError(f"threads refresh: {_meta_error_message(data, resp.status_code, access_token)}")
    return data


def publish_instagram(
    bundle: PostBundle,
    image_urls: Sequence[str],
    *,
    user_id: str,
    access_token: str,
    graph_version: str = "v22.0",
    transport: Transport | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> PublishResult:
    """Публикует фото или карусель (2..10) в Instagram через Graph API."""
    if not user_id or not access_token:
        raise SocialPublishError("instagram: не заданы IG_USER_ID / IG_ACCESS_TOKEN")
    _require_https_urls(image_urls, "instagram", max_items=10)
    http = transport or urllib_transport
    host = IG_HOST_FMT.format(version=graph_version.strip("/") or "v22.0")
    base = f"{host}/{user_id}"

    try:
        if len(image_urls) == 1:
            payload: dict[str, Any] = {
                "image_url": image_urls[0],
                "caption": bundle.instagram_caption,
                "access_token": access_token,
            }
            if bundle.alt_texts:
                payload["alt_text"] = bundle.alt_texts[0]
            r_parent = http("POST", f"{base}/media", data=payload, timeout=30.0)
            parent_data = _parse_json(r_parent, "instagram", access_token)
            if r_parent.status_code != 200 or "id" not in parent_data:
                raise SocialPublishError(
                    f"instagram: {_meta_error_message(parent_data, r_parent.status_code, access_token)}"
                )
            creation_id = str(parent_data["id"])
        else:
            child_ids: list[str] = []
            for idx, url in enumerate(image_urls):
                child_payload: dict[str, Any] = {
                    "image_url": url,
                    "is_carousel_item": "true",
                    "access_token": access_token,
                }
                if idx < len(bundle.alt_texts) and bundle.alt_texts[idx]:
                    child_payload["alt_text"] = bundle.alt_texts[idx]
                r_child = http("POST", f"{base}/media", data=child_payload, timeout=30.0)
                child_data = _parse_json(r_child, "instagram", access_token)
                if r_child.status_code != 200 or "id" not in child_data:
                    raise SocialPublishError(
                        f"instagram: {_meta_error_message(child_data, r_child.status_code, access_token)}"
                    )
                child_ids.append(str(child_data["id"]))
                if idx + 1 < len(image_urls):
                    sleep(1.0)

            parent_payload: dict[str, Any] = {
                "media_type": "CAROUSEL",
                "children": ",".join(child_ids),
                "caption": bundle.instagram_caption,
                "access_token": access_token,
            }
            r_parent = http("POST", f"{base}/media", data=parent_payload, timeout=30.0)
            parent_data = _parse_json(r_parent, "instagram", access_token)
            if r_parent.status_code != 200 or "id" not in parent_data:
                raise SocialPublishError(
                    f"instagram: {_meta_error_message(parent_data, r_parent.status_code, access_token)}"
                )
            creation_id = str(parent_data["id"])

        _poll_meta_container(
            http,
            f"{host}/{creation_id}",
            fields="status_code",
            status_key="status_code",
            access_token=access_token,
            platform="instagram",
            sleep=sleep,
        )

        r_pub = http(
            "POST",
            f"{base}/media_publish",
            data={"creation_id": creation_id, "access_token": access_token},
            timeout=30.0,
        )
        pub_data = _parse_json(r_pub, "instagram", access_token)
        if r_pub.status_code != 200 or "id" not in pub_data:
            raise SocialPublishError(f"instagram: {_meta_error_message(pub_data, r_pub.status_code, access_token)}")
        return PublishResult("instagram", "published", str(pub_data["id"]))
    except HttpError as exc:
        raise SocialPublishError(f"instagram: {sanitize_secret(str(exc), access_token)}") from exc


def publish_vk(
    bundle: PostBundle,
    slide_paths: Sequence[Path],
    *,
    group_id: str | int,
    access_token: str,
    api_version: str = "5.199",
    transport: Transport | None = None,
) -> PublishResult:
    """Публикует пост с загруженными JPEG-слайдами и ссылкой на гайд на стене сообщества ВК."""
    if not str(group_id).strip() or not access_token:
        raise SocialPublishError("vk: не заданы VK_GROUP_ID / VK_ACCESS_TOKEN")
    if not slide_paths:
        raise SocialPublishError("vk: нет локальных файлов слайдов")
    try:
        gid = abs(int(str(group_id).strip().lstrip("-")))
    except ValueError as exc:
        raise SocialPublishError("vk: VK_GROUP_ID должен быть числом") from exc

    http = transport or urllib_transport

    def vk_call(method: str, params: dict[str, Any]) -> Any:
        body = {**params, "access_token": access_token, "v": api_version}
        resp = http("POST", f"{VK_HOST}/{method}", data=body, timeout=30.0)
        data = _parse_json(resp, f"vk.{method}", access_token)
        if resp.status_code != 200:
            raise SocialPublishError(sanitize_secret(f"vk.{method}: HTTP {resp.status_code}", access_token))
        if "error" in data:
            err = data["error"]
            msg = err.get("error_msg", str(err)) if isinstance(err, dict) else str(err)
            code = err.get("error_code", "") if isinstance(err, dict) else ""
            raise SocialPublishError(sanitize_secret(f"vk.{method}: {msg} (code={code})", access_token))
        if "response" not in data:
            raise SocialPublishError(f"vk.{method}: нет поля response")
        return data["response"]

    try:
        attachments: list[str] = []
        for path in slide_paths:
            srv = vk_call("photos.getWallUploadServer", {"group_id": gid})
            upload_url = str(srv.get("upload_url") or "")
            if not upload_url:
                raise SocialPublishError("vk: не получен upload_url")

            up_resp = http(
                "POST",
                upload_url,
                files={"photo": (path.name, path.read_bytes(), "image/jpeg")},
                timeout=60.0,
            )
            up_data = _parse_json(up_resp, "vk.upload", access_token)
            if up_resp.status_code != 200 or not up_data.get("photo") or up_data.get("photo") == "[]":
                raise SocialPublishError(
                    sanitize_secret(f"vk.upload: пустой ответ загрузки (HTTP {up_resp.status_code})", access_token)
                )

            saved = vk_call(
                "photos.saveWallPhoto",
                {
                    "group_id": gid,
                    "server": up_data["server"],
                    "photo": up_data["photo"],
                    "hash": up_data["hash"],
                },
            )
            if not isinstance(saved, list) or not saved:
                raise SocialPublishError("vk.photos.saveWallPhoto: пустой список")
            item = saved[0]
            attachments.append(f"photo{item['owner_id']}_{item['id']}")

        if bundle.vk_link:
            attachments.append(bundle.vk_link)

        res = vk_call(
            "wall.post",
            {
                "owner_id": -gid,
                "from_group": 1,
                "message": bundle.vk_text,
                "attachments": ",".join(attachments),
            },
        )
        post_id = str(res.get("post_id", "")) if isinstance(res, dict) else str(res)
        return PublishResult("vk", "published", post_id)
    except HttpError as exc:
        raise SocialPublishError(f"vk: {sanitize_secret(str(exc), access_token)}") from exc


def _tg_preview_summary(bundle: PostBundle) -> str:
    text = (
        f"Превью текстов ({bundle.lang.upper()} · {bundle.city_id}:{bundle.dish_id})\n\n"
        f"— THREADS ({bundle.threads_topic}) —\n{bundle.threads_text}\n\n"
        f"— INSTAGRAM —\n{bundle.instagram_caption}\n\n"
        f"— VK —\n{bundle.vk_text}"
    )
    if len(text) > 3900:
        return text[:3899] + "…"
    return text


def publish_telegram(
    bundle: PostBundle,
    slide_paths: Sequence[Path],
    *,
    bot_token: str,
    chat_id: str,
    mode: str = "preview",
    transport: Transport | None = None,
) -> PublishResult:
    """Отправляет карусель локальных JPEG в Telegram через sendMediaGroup.

    В режиме preview дополнительно шлёт текстовое сообщение с черновиками для Threads/IG/VK.
    """
    if not bot_token or not str(chat_id).strip():
        raise SocialPublishError("telegram: не заданы TELEGRAM_BOT_TOKEN / chat_id")
    if not slide_paths:
        raise SocialPublishError("telegram: нет локальных файлов слайдов")
    http = transport or urllib_transport

    media: list[dict[str, Any]] = []
    files: dict[str, tuple[str, bytes, str]] = {}
    for idx, path in enumerate(slide_paths):
        field = f"slide_{idx}"
        item: dict[str, Any] = {"type": "photo", "media": f"attach://{field}"}
        if idx == 0:
            item["caption"] = bundle.telegram_html
            item["parse_mode"] = "HTML"
        media.append(item)
        files[field] = (path.name, path.read_bytes(), "image/jpeg")

    try:
        url = TG_HOST_FMT.format(token=bot_token, method="sendMediaGroup")
        resp = http(
            "POST",
            url,
            data={"chat_id": str(chat_id), "media": json.dumps(media, ensure_ascii=False)},
            files=files,
            timeout=60.0,
        )
        data = _parse_json(resp, "telegram.sendMediaGroup", bot_token)
        if resp.status_code != 200 or not data.get("ok"):
            desc = sanitize_secret(str(data.get("description", resp.status_code)), bot_token)
            raise SocialPublishError(f"telegram.sendMediaGroup: {desc}")
        result_items = data.get("result") or []
        first_id = str(result_items[0].get("message_id", "")) if result_items else ""

        if mode == "preview":
            msg_url = TG_HOST_FMT.format(token=bot_token, method="sendMessage")
            r_msg = http(
                "POST",
                msg_url,
                json_body={
                    "chat_id": str(chat_id),
                    "text": _tg_preview_summary(bundle),
                    "disable_web_page_preview": True,
                },
                timeout=30.0,
            )
            msg_data = _parse_json(r_msg, "telegram.sendMessage", bot_token)
            if r_msg.status_code != 200 or not msg_data.get("ok"):
                desc = sanitize_secret(str(msg_data.get("description", r_msg.status_code)), bot_token)
                raise SocialPublishError(f"telegram.sendMessage: {desc}")
            return PublishResult("telegram", "preview_sent", first_id)

        return PublishResult("telegram", "published", first_id)
    except HttpError as exc:
        raise SocialPublishError(f"telegram: {sanitize_secret(str(exc), bot_token)}") from exc
