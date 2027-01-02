"""Pydantic-схемы ответов и входных событий для публичного Web API."""

from typing import Literal

from pydantic import BaseModel, Field

LangCode = Literal["ru", "en", "zh"]
PlaceKind = Literal["all", "restaurant", "cafe", "bar"]
EventType = Literal["ad_view", "ad_click", "cpa_view", "cpa_click", "pageview"]


class SearchRequest(BaseModel):
    """Тело POST /v1/search — координаты передаются вне URL query string."""

    lat: float = Field(..., ge=-90.0, le=90.0)
    lon: float = Field(..., ge=-180.0, le=180.0)
    radius: int = Field(default=500, ge=100, le=1000)
    kind: PlaceKind = "all"
    dish: str | None = None
    city: str | None = None
    lang: LangCode = "en"


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    redis: bool
    overture: bool
    cities: int


class GeoCenter(BaseModel):
    lat: float
    lon: float


class CitySummary(BaseModel):
    id: str
    name: str
    country_code: str
    center: GeoCenter
    radius_km: float
    dishes_count: int
    guide_path: str


class CitiesResponse(BaseModel):
    cities: list[CitySummary] = Field(default_factory=list)


class DishImage(BaseModel):
    url: str
    author: str | None = None
    license: str | None = None
    source_url: str | None = None


class SpecialtyDish(BaseModel):
    id: str
    title: str
    title_local: str
    title_ascii: str
    short_desc: str
    how_to_eat: str
    locality_type: str = "city_specialty"
    cuisine_tags: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    image: DishImage | None = None


class SpecialtiesResponse(BaseModel):
    supported: bool = True
    city: CitySummary | None = None
    dishes: list[SpecialtyDish] = Field(default_factory=list)


class PlaceCard(BaseModel):
    pid: str
    name: str
    cat: str | None = None
    street: str | None = None
    dist: int | None = None
    arrow: str | None = None
    lat: float | None = None
    lon: float | None = None
    hours: str | None = None
    likely_closed: bool = False
    up: int = 0
    down: int = 0
    rating: float | None = None
    rsrc: str | None = None
    map: str | None = None
    share: str | None = None


class PartnerCard(BaseModel):
    id: str
    dist: int
    title: str
    text: str
    url: str
    map: str | None = None
    promo: str | None = None
    sponsored: Literal[True] = True


class CpaLinkItem(BaseModel):
    network: str
    label: str
    url: str


class CpaPayload(BaseModel):
    city_id: str
    city_name: str
    items: list[CpaLinkItem] = Field(default_factory=list)


class SearchResponse(BaseModel):
    supported: bool = True
    reason: str | None = None
    city_id: str | None = None
    dish_id: str | None = None
    dish_title: str | None = None
    provider: str = ""
    radius_asked: int | None = None
    radius_used: int | None = None
    degraded: bool = False
    places: list[PlaceCard] = Field(default_factory=list)
    partner: PartnerCard | None = None
    cpa: CpaPayload | None = None
    attribution: str = ""
    bot_url: str = ""


class EventRequest(BaseModel):
    type: EventType
    id: str = Field(..., min_length=1, max_length=64)
    network: str | None = Field(default=None, max_length=32)
    source: str | None = Field(default=None, max_length=16)


class EventResponse(BaseModel):
    recorded: bool
