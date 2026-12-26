"""CLI автопостинга в соцсети (Волна 1):

    python -m scripts.social list [--lang ru|en] [--all]
    python -m scripts.social render [--dish city:id] [--city id] [--lang ru|en] [--out _social]
    python -m scripts.social publish [--manifest _social/manifest.json] [--targets telegram,vk,threads,instagram] [--mode preview|auto] [--dry-run]
    python -m scripts.social refresh-threads-token [--show-token]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Mapping
from datetime import date
from pathlib import Path

from scripts.social.cards import render_carousel
from scripts.social.content import (
    SUPPORTED_LANGS,
    PostBundle,
    SocialError,
    build_bundle,
    eligible_dishes,
    pick_dish,
)
from scripts.social.http import Transport
from scripts.social.publishers import (
    PublishResult,
    SocialPublishError,
    check_public_media_urls,
    publish_instagram,
    publish_telegram,
    publish_threads,
    publish_vk,
    refresh_threads_token,
)
from seo.config import Config, load

ALL_TARGETS = ("telegram", "vk", "threads", "instagram")


def _parse_targets(raw: str) -> list[str]:
    items = [t.strip().lower() for t in raw.split(",") if t.strip()]
    if not items:
        return list(ALL_TARGETS)
    unknown = [t for t in items if t not in ALL_TARGETS]
    if unknown:
        raise SocialError(f"неизвестные площадки: {', '.join(unknown)}; доступны: {', '.join(ALL_TARGETS)}")
    seen: list[str] = []
    for item in items:
        if item not in seen:
            seen.append(item)
    return seen


def _media_urls(bundle: PostBundle, slide_names: list[str], media_base_url: str) -> list[str]:
    base = media_base_url.strip().rstrip("/")
    if not base:
        return []
    return [f"{base}/{bundle.rel_dir}/{name}" for name in slide_names]


def _write_manifest(out_dir: Path, bundle: PostBundle, slide_paths: list[Path], media_base_url: str) -> Path:
    slide_names = [p.name for p in slide_paths]
    manifest = {
        "bundle": bundle.to_dict(),
        "slides": [f"{bundle.rel_dir}/{name}" for name in slide_names],
        "media_urls": _media_urls(bundle, slide_names, media_base_url),
    }
    manifest_path = out_dir / "manifest.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest_path


def _load_manifest(manifest_path: Path) -> tuple[PostBundle, list[Path], list[str]]:
    if not manifest_path.is_file():
        raise SocialError(f"манифест не найден: {manifest_path}")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    bundle = PostBundle.from_dict(data["bundle"])
    base_dir = manifest_path.parent
    slide_paths = [base_dir / rel for rel in data.get("slides", [])]
    if not slide_paths:
        raise SocialError("в манифесте нет списка slides")
    for p in slide_paths:
        if not p.is_file():
            raise SocialError(f"файл слайда не найден: {p}")
    media_urls = [str(u) for u in data.get("media_urls", []) if str(u).strip()]
    return bundle, slide_paths, media_urls


def _cmd_list(cfg: Config, args: argparse.Namespace) -> int:
    require_image = not args.all
    pool = eligible_dishes(cfg, require_image=require_image)
    if args.city:
        pool = [(c, d) for c, d in pool if c.id == args.city]
    print(f"Подходящих блюд: {len(pool)} (require_image={require_image})")
    if not pool:
        return 0
    picked_city, picked_dish = pick_dish(
        cfg,
        city_id=args.city or None,
        today=date.today(),
        interval_days=args.interval_days,
        require_image=require_image,
    )
    print(f"Сегодня по ротации: {picked_city.id}:{picked_dish['id']}")
    for city, dish in pool:
        title = dish.get("title_ru") if args.lang == "ru" else (dish.get("title_en") or dish.get("title_local"))
        has_img = "img" if (dish.get("image") or {}).get("url") else "no-img"
        print(f"- {city.id}:{dish['id']} [{has_img}] {title}")
    return 0


def _cmd_render(cfg: Config, args: argparse.Namespace, transport: Transport | None, env: Mapping[str, str]) -> int:
    city, dish = pick_dish(
        cfg,
        dish_ref=args.dish or None,
        city_id=args.city or None,
        today=date.today(),
        interval_days=args.interval_days,
        require_image=True,
    )
    bundle = build_bundle(cfg, city, dish, lang=args.lang)
    out_dir = Path(args.out)
    slide_dir = out_dir / bundle.rel_dir
    slide_paths = render_carousel(
        bundle,
        slide_dir,
        transport=transport,
        fetch_photo=not args.no_photo_fetch,
        strict_photo=args.strict_photo,
    )
    media_base_url = args.media_base_url or env.get("SOCIAL_MEDIA_BASE_URL", "")
    manifest_path = _write_manifest(out_dir, bundle, slide_paths, media_base_url)
    print(f"Собрано {len(slide_paths)} слайда: {bundle.city_id}:{bundle.dish_id} ({bundle.lang})")
    print(f"Манифест: {manifest_path}")
    for p in slide_paths:
        print(f"  {p} ({p.stat().st_size} байт)")
    return 0


def _dispatch_target(
    target: str,
    bundle: PostBundle,
    slide_paths: list[Path],
    media_urls: list[str],
    *,
    mode: str,
    dry_run: bool,
    strict: bool,
    skip_url_check: bool,
    url_checked: dict[str, bool],
    env: Mapping[str, str],
    transport: Transport | None,
) -> PublishResult:
    if dry_run:
        return PublishResult(target, "dry_run", detail="dry-run")

    # В режиме preview реально отправляется только превью в личку админа Telegram.
    if mode == "preview" and target != "telegram":
        return PublishResult(target, "dry_run", detail="preview mode (только превью в Telegram)")

    if target == "telegram":
        token = env.get("TELEGRAM_BOT_TOKEN", "").strip()
        chat_id = env.get("ADMIN_ID" if mode == "preview" else "CHANNEL_ID", "").strip()
        if not token or not chat_id:
            if strict:
                raise SocialPublishError(
                    f"telegram: не заданы TELEGRAM_BOT_TOKEN и {'ADMIN_ID' if mode == 'preview' else 'CHANNEL_ID'}"
                )
            return PublishResult(target, "skipped", detail="нет кредов telegram")
        return publish_telegram(bundle, slide_paths, bot_token=token, chat_id=chat_id, mode=mode, transport=transport)

    if target == "vk":
        group_id = env.get("VK_GROUP_ID", "").strip()
        token = env.get("VK_ACCESS_TOKEN", "").strip()
        if not group_id or not token:
            if strict:
                raise SocialPublishError("vk: не заданы VK_GROUP_ID / VK_ACCESS_TOKEN")
            return PublishResult(target, "skipped", detail="нет кредов vk")
        return publish_vk(bundle, slide_paths, group_id=group_id, access_token=token, transport=transport)

    if target == "threads":
        user_id = env.get("THREADS_USER_ID", "").strip()
        token = env.get("THREADS_ACCESS_TOKEN", "").strip()
        if not user_id or not token:
            if strict:
                raise SocialPublishError("threads: не заданы THREADS_USER_ID / THREADS_ACCESS_TOKEN")
            return PublishResult(target, "skipped", detail="нет кредов threads")
        if not media_urls:
            raise SocialPublishError("threads: нужен SOCIAL_MEDIA_BASE_URL / --media-base-url")
        if not skip_url_check and not url_checked.get("ok"):
            check_public_media_urls(media_urls, transport=transport)
            url_checked["ok"] = True
        return publish_threads(bundle, media_urls, user_id=user_id, access_token=token, transport=transport)

    if target == "instagram":
        user_id = env.get("IG_USER_ID", "").strip()
        token = env.get("IG_ACCESS_TOKEN", "").strip()
        version = env.get("IG_GRAPH_VERSION", "v22.0").strip() or "v22.0"
        if not user_id or not token:
            if strict:
                raise SocialPublishError("instagram: не заданы IG_USER_ID / IG_ACCESS_TOKEN")
            return PublishResult(target, "skipped", detail="нет кредов instagram")
        if not media_urls:
            raise SocialPublishError("instagram: нужен SOCIAL_MEDIA_BASE_URL / --media-base-url")
        if not skip_url_check and not url_checked.get("ok"):
            check_public_media_urls(media_urls, transport=transport)
            url_checked["ok"] = True
        return publish_instagram(
            bundle,
            media_urls,
            user_id=user_id,
            access_token=token,
            graph_version=version,
            transport=transport,
        )

    raise SocialPublishError(f"неизвестная площадка: {target}")


def _cmd_publish(cfg: Config, args: argparse.Namespace, transport: Transport | None, env: Mapping[str, str]) -> int:
    targets = _parse_targets(args.targets)
    media_base_url = args.media_base_url or env.get("SOCIAL_MEDIA_BASE_URL", "")
    if args.manifest:
        bundle, slide_paths, manifest_urls = _load_manifest(Path(args.manifest))
        media_urls = (
            _media_urls(bundle, [p.name for p in slide_paths], media_base_url)
            if media_base_url
            else manifest_urls
        )
    else:
        city, dish = pick_dish(
            cfg,
            dish_ref=args.dish or None,
            city_id=args.city or None,
            today=date.today(),
            interval_days=args.interval_days,
            require_image=True,
        )
        bundle = build_bundle(cfg, city, dish, lang=args.lang)
        out_dir = Path(args.out)
        slide_paths = render_carousel(
            bundle,
            out_dir / bundle.rel_dir,
            transport=transport,
            fetch_photo=not args.no_photo_fetch,
            strict_photo=args.strict_photo,
        )
        media_urls = _media_urls(bundle, [p.name for p in slide_paths], media_base_url)
        _write_manifest(out_dir, bundle, slide_paths, media_base_url)

    print(f"Пост: {bundle.city_id}:{bundle.dish_id} ({bundle.lang}) | режим={args.mode} | dry_run={args.dry_run}")
    errors = 0
    url_checked: dict[str, bool] = {}
    for target in targets:
        try:
            res = _dispatch_target(
                target,
                bundle,
                slide_paths,
                media_urls,
                mode=args.mode,
                dry_run=args.dry_run,
                strict=args.strict,
                skip_url_check=args.skip_url_check,
                url_checked=url_checked,
                env=env,
                transport=transport,
            )
        except SocialPublishError as exc:
            res = PublishResult(target, "error", detail=str(exc))
            errors += 1
        extra = f" id={res.post_id}" if res.post_id else ""
        detail = f" ({res.detail})" if res.detail else ""
        print(f"  [{res.status}] {res.platform}{extra}{detail}")
    return 1 if errors else 0


def _cmd_refresh_threads(args: argparse.Namespace, transport: Transport | None, env: Mapping[str, str]) -> int:
    token = env.get("THREADS_ACCESS_TOKEN", "").strip()
    data = refresh_threads_token(token, transport=transport)
    expires_sec = int(data.get("expires_in", 0) or 0)
    days = round(expires_sec / 86400, 1) if expires_sec else 0
    print(f"Токен Threads обновлён. Срок действия: {expires_sec} с (~{days} дн.)")
    if args.show_token:
        print(data["access_token"])
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m scripts.social", description=__doc__)
    sub = ap.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="показать пул блюд и текущее блюдо по ротации")
    p_list.add_argument("--lang", choices=SUPPORTED_LANGS, default="ru")
    p_list.add_argument("--city", default="")
    p_list.add_argument("--all", action="store_true", help="включая блюда без фото")
    p_list.add_argument("--interval-days", type=int, default=3)

    p_render = sub.add_parser("render", help="собрать 3 JPEG-слайда и manifest.json")
    p_render.add_argument("--dish", default="")
    p_render.add_argument("--city", default="")
    p_render.add_argument("--lang", choices=SUPPORTED_LANGS, default="ru")
    p_render.add_argument("--out", default="_social")
    p_render.add_argument("--media-base-url", default="")
    p_render.add_argument("--interval-days", type=int, default=3)
    p_render.add_argument("--no-photo-fetch", action="store_true")
    p_render.add_argument("--strict-photo", action="store_true")

    p_pub = sub.add_parser("publish", help="опубликовать карусель в выбранные площадки")
    p_pub.add_argument("--manifest", default="")
    p_pub.add_argument("--dish", default="")
    p_pub.add_argument("--city", default="")
    p_pub.add_argument("--lang", choices=SUPPORTED_LANGS, default="ru")
    p_pub.add_argument("--out", default="_social")
    p_pub.add_argument("--targets", default=",".join(ALL_TARGETS))
    p_pub.add_argument("--mode", choices=("preview", "auto"), default="preview")
    p_pub.add_argument("--media-base-url", default="")
    p_pub.add_argument("--interval-days", type=int, default=3)
    p_pub.add_argument("--no-photo-fetch", action="store_true")
    p_pub.add_argument("--strict-photo", action="store_true")
    p_pub.add_argument("--dry-run", action="store_true")
    p_pub.add_argument("--strict", action="store_true", help="ошибка, если не заданы креды площадки")
    p_pub.add_argument("--skip-url-check", action="store_true")

    p_ref = sub.add_parser("refresh-threads-token", help="продлить долгосрочный токен Threads")
    p_ref.add_argument("--show-token", action="store_true", help="вывести новый токен в stdout")
    return ap


def main(
    argv: list[str] | None = None,
    *,
    cfg: Config | None = None,
    transport: Transport | None = None,
    env: Mapping[str, str] | None = None,
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cur_env = env if env is not None else os.environ
    try:
        if args.command == "refresh-threads-token":
            return _cmd_refresh_threads(args, transport, cur_env)
        cur_cfg = cfg or load()
        if args.command == "list":
            return _cmd_list(cur_cfg, args)
        if args.command == "render":
            return _cmd_render(cur_cfg, args, transport, cur_env)
        if args.command == "publish":
            return _cmd_publish(cur_cfg, args, transport, cur_env)
    except (SocialError, SocialPublishError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    sys.exit(main())
