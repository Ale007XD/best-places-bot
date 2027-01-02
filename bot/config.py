from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Корень проекта вычисляется относительно этого файла — не зависит от CWD.
_ENV_FILE = Path(__file__).parent.parent / ".env"


class Settings(BaseSettings):
    """
    Переменные окружения.

    Для запуска обязателен только BOT_TOKEN. FSQ_API_KEY нужен для рейтингов и запасного провайдера. Остальное — опционально:
    пустое значение в .env (`MAPBOX_TOKEN=`) трактуется как «не задано».
    """

    model_config = SettingsConfigDict(
        env_file=_ENV_FILE,
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    # --- обязательные ---
    BOT_TOKEN: str
    FSQ_API_KEY: str = ""  # Foursquare Service Key (Bearer); пусто — без рейтингов и без FSQ-провайдера

    # --- опциональные ---
    FSQ_API_VERSION: str = "2025-06-17"
    # Платные Premium-поля Foursquare (rating, stats, price, photos). По умолчанию ВЫКЛ (COGS=$0):
    # при заданном FSQ_API_KEY используется только бесплатный базовый уровень (base) как фолбэк.
    FSQ_PREMIUM_ENABLED: bool = False
    MAPBOX_TOKEN: str = ""  # аварийный фолбэк, если Foursquare недоступен
    # Geoapify (данные OSM): базовый слой без рейтингов. Ключ — на geoapify.com (бесплатно
    # 3 000 кредитов/день); без ключа провайдер пропускается.
    GEOAPIFY_API_KEY: str = ""
    GEOAPIFY_URL: str = "https://api.geoapify.com/v2/places"
    # Поиск блюда проверяет НАЗВАНИЯ, а не 3 ближайших: обычный лимит (100) в плотном центре
    # обрезает набор на ~500 м. Здесь лимит выше (макс. 500 у Geoapify); стоит 1 кредит + 1 за
    # каждые 20 мест, т.е. ~16 кредитов на промах кэша при 300. Ключ кэша отдельный.
    GEOAPIFY_DISH_LIMIT: int = 300
    # Порядок провайдеров БАЗОВОГО поиска; один запрос обслуживается ОДНИМ провайдером
    # (первый с >= 3 местами, иначе тот, у кого мест больше) — данные разных источников не
    # смешиваются (лицензии Foursquare и OSM/ODbL). Своё зеркало Overpass → локальная
    # выжимка Overture → Geoapify → бесплатный FSQ base.
    BASE_PROVIDERS: str = "overpass,overture,geoapify,fsq"
    # Кэш данных OSM/Geoapify (ODbL это допускает). Ответы Foursquare не хранятся вообще:
    # правила Foursquare запрещают серверный кэш.
    OSM_CACHE_TTL: int = 86400
    # OpenStreetMap (Overpass): бесплатный фолбэк без ключа, места без рейтинга
    OVERPASS_ENABLED: bool = True
    # Overture Maps Places (CDLA Permissive 2.0, кэш разрешён): локальная SQLite-выжимка
    # из scripts/overture_sync.py — без ключей, квот и сети. Нет файла — провайдер
    # молча пропускается (анонимный доступ к S3 нужен только при пересборке базы).
    OVERTURE_ENABLED: bool = True
    OVERTURE_DB: str = "bot/data/overture_places.db"  # путь от корня проекта
    # Один или несколько адресов через запятую; пробуются по порядку.
    # В проде первым стоит своё зеркало (OVERPASS_URL в .env), далее — аварийные публичные:
    # private.coffee (бывший kumi.systems) и VK Maps (без лимита FOSSGIS overpass-api.de).
    OVERPASS_URL: str = (
        "https://overpass.private.coffee/api/interpreter,"
        "https://maps.vk.com/osm/tools/overpass/api/interpreter"
    )
    ADMIN_ID: int = 0  # Telegram user_id: /feedback и /stats (0 = выключено)
    REDIS_URL: str = "redis://redis:6379/0"

    # --- монетизация / геймификация ---
    # Стартовое значение; дальше админ переключает командой /money on|off (хранится в Redis).
    # По умолчанию ВЫКЛ: после обновления никто не упрётся в paywall, пока вы сами не включите.
    QUOTA_ENABLED: bool = False
    # Тизер: сколько поисков С РЕЙТИНГАМИ И ФОТО в день бесплатно (дальше — базовая выдача без
    # них; расширенные поля Foursquare платные). Pro / бонусные поиски открывают рейтинги.
    FREE_SEARCHES_PER_DAY: int = 1
    BASE_DAILY_LIMIT: int = 30  # потолок базовых (без рейтингов) поисков в день — защита инфраструктуры
    PHOTOS_ENABLED: bool = True
    # Вид выдачи (админ переключает на лету: /layout):
    #   "classic" — заголовок + карточки-фото, по одному сообщению на место (бывший "cards");
    #   "compact" — одно HTML-сообщение со сворачиваемыми цитатами;
    #   "rich"    — Rich Message (Bot API 10.3+) для всей выдачи: блоки мест с кнопками внутри;
    #   "smart"   — Rich для базовой выдачи + HTML-виджет (sendWidget, Bot API 10.4) для платной
    #               в личке, с авто-фолбэком на Rich (группы, ошибка виджета).
    RESULTS_LAYOUT: str = "smart"
    # Custom emoji (id) на акцентной кнопке апселла: icon_custom_emoji_id / <tg-emoji>.
    # Работает, только если у владельца бота Telegram Premium (Bot API 9.4); пусто — обычный ⭐.
    UPSELL_EMOJI_ID: str = ""
    PRO_DAILY_LIMIT: int = 100  # fair-use потолок поисков с рейтингами для Pro
    STREAK_BONUS_CAP: int = 2  # макс. прибавка к дневному лимиту поисков с рейтингами за серию дней
    QUOTA_UTC_OFFSET_HOURS: int = 7  # когда «наступает» новый день (7 = Вьетнам)
    REFERRAL_BONUS: int = 5  # бонусных поисков обоим за приглашённого
    REFERRAL_MAX_REWARDED: int = 20  # потолок наград за рефералы на одного пользователя
    VOTE_REWARD_EVERY: int = 3  # каждые N новых отметок «был здесь» = +1 бонусный поиск (0 = выкл.)
    VOTE_REWARD_DAILY_CAP: int = 3  # максимум таких наград в день
    CLOSED_REPORTS_THRESHOLD: int = 2  # жалоб «закрыто» от разных людей, после которых место скрывается (админ — сразу)
    CLOSED_DAILY_LIMIT: int = 20  # жалоб «закрыто» от одного пользователя в день (админ — без лимита)
    CLOSED_TTL_DAYS: int = 60  # сколько дней действует скрытие
    SITE_URL: str = ""  # сайт проекта (GitHub Pages), без «/» в конце; пусто — ссылки не добавляются
    CHANNEL_ID: str = ""  # канал для объявлений: @username или -100…; бот — админ канала с правом публикации
    SUPPORT_URL: str = ""  # куда направлять вопросы по оплате (аккаунт поддержки / чат), необязательно
    # CPA-партнёрки (декларативно в bot/data/cpa.json): пусто — сеть не показывается.
    CPA_TRAVELPAYOUTS_MARKER: str = ""  # маркер Travelpayouts
    CPA_TRAVELPAYOUTS_TRS: str = ""  # ID проекта Travelpayouts (trs, опционально)
    CPA_SHORT_URLS: str = ""  # короткие ссылки CPA (airalo=https://...,gettransfer=... или JSON)
    CPA_GYG_PARTNER_ID: str = ""  # partner_id GetYourGuide
    CPA_AIRALO_REF: str = ""  # реферальный код Airalo (прямой, без Travelpayouts)
    CPA_KLOOK_AID: str = ""  # прямой partner aid Klook (без Travelpayouts)
    # Языки Telegram-бота, для которых отключены B2B-слоты, CPA и купоны за 👍 (например, "ru"
    # из-за запрета рекламы в Telegram в РФ с 01.01.2027, ч. 10.7 ст. 5 38-ФЗ). Веб-версию
    # (bot/web_api/) ограничение не затрагивает. Пустая строка — разрешено для всех языков.
    BOT_ADS_DISABLED_LANGS: str = "ru"
    # Еженедельные авто-отчёты партнёрам (Спринт 5)
    PARTNER_REPORT_ENABLED: bool = False  # включить фоновую еженедельную рассылку отчётов
    PARTNER_REPORT_WEEKDAY: int = 0  # день недели (0 = пн .. 6 = вс)
    PARTNER_REPORT_HOUR: int = 10  # час отправки по QUOTA_UTC_OFFSET_HOURS
    SPECIALTIES_SHOW_UNVERIFIED: bool = False  # показывать непроверенные блюда (только для проверки словаря)
    STARS_PRICE_PACK20: int = 50
    STARS_PRICE_PRO_WEEK: int = 100
    STARS_PRICE_PRO_MONTH: int = 300
    STARS_PRICE_FREEZE: int = 15
    STARS_PRICE_TIP_COFFEE: int = 25
    STARS_PRICE_TIP_SUPPORTER: int = 100

    # Поиск по адресу/названию (OpenStreetMap Nominatim, текст запроса уходит на их сервер)
    GEOCODER_ENABLED: bool = True
    GEOCODER_URL: str = "https://nominatim.openstreetmap.org/search"

    # Inline: сколько ближайших мест, радиус по умолчанию/потолок и срок жизни «последней
    # точки» (inline-запрос не всегда несёт геопозицию — тогда берём присланную боту).
    INLINE_RESULTS: int = 3
    INLINE_DEFAULT_RADIUS: int = 200
    INLINE_MAX_RADIUS: int = 1000
    LASTLOC_TTL_HOURS: int = 6

    # Дефолты экрана параметров (если у пользователя нет сохранённых)
    DEFAULT_RADIUS: int = 200
    DEFAULT_MIN_RATING: float = 4.0

    # --- Публичный read-only HTTP API (bot/web_api) ---
    WEB_API_HOST: str = "0.0.0.0"
    WEB_API_PORT: int = 8080
    WEB_API_CORS_ORIGINS: str = (
        "https://nearbyninja.top,http://localhost:8000,http://127.0.0.1:8000"
    )
    WEB_API_PROVIDERS: str = "overpass,overture"
    WEB_API_DEGRADED_PROVIDERS: str = "overture,overpass"
    WEB_API_RATE_LIMIT_PER_MIN: int = 30
    WEB_API_TRUSTED_PROXIES: str = ""
    WEB_API_REAL_IP_HEADER: str = "CF-Connecting-IP"
    WEB_API_COVERAGE_FACTOR: float = 1.5
    WEB_API_MIN_COVERAGE_KM: float = 30.0
    WEB_API_BOT_USERNAME: str = ""  # пусто — из site/config.json (если есть) или NearbyNinjaBot


# Единый экземпляр настроек для всего приложения.
settings = Settings()  # type: ignore[call-arg]  # обязательные поля приходят из окружения
