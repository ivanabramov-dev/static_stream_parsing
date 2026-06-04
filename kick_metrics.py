import re
from dataclasses import dataclass, field
from urllib.parse import urlparse, parse_qs
import asyncio

from curl_cffi.requests import AsyncSession

BASE = "https://kick.com"
IMPERSONATE = "chrome124"  # TLS-профиль для обхода Cloudflare


@dataclass
class KickMetrics:
    """Результат запроса метрик."""

    url: str
    url_type: str  # "channel" | "vod" | "clip"
    slug: str | None = None
    resource_id: str | None = None

    followers: int | None = None
    views: int | None = None
    likes: int | None = None
    is_live: bool | None = None
    live_viewers: int | None = None
    title: str | None = None

    extra: dict = field(default_factory=dict)


_UUID = r"[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}"
_CLIP_PATH = re.compile(r"/[\w-]+/clips/(clip_[\w-]+)", re.I)
_VOD_PATH = re.compile(rf"/[\w-]+/videos/({_UUID})", re.I)
_VOD_ALT = re.compile(rf"/video/({_UUID})", re.I)


def parse_kick_url(url: str) -> dict:
    """
    Разбирает ссылку Kick.com и возвращает тип + slug + id.

    Поддерживаемые форматы:
      - kick.com/{slug}                         → channel
      - kick.com/{slug}/videos/{uuid}            → vod
      - kick.com/video/{uuid}                    → vod
      - kick.com/{slug}/clips/{clip_id}          → clip
      - kick.com/{slug}?clip={clip_id}           → clip
    """
    parsed = urlparse(url if "://" in url else f"https://{url}")
    path = parsed.path.rstrip("/")
    parts = [s for s in path.split("/") if s]
    qs = parse_qs(parsed.query)

    # Клип — путь /slug/clips/clip_xxx
    m = _CLIP_PATH.search(path)
    if m:
        return {"type": "clip", "slug": parts[0], "id": m.group(1)}

    # Клип — query ?clip=clip_xxx
    if "clip" in qs:
        return {"type": "clip", "slug": parts[0] if parts else None, "id": qs["clip"][0]}

    # VOD — /slug/videos/uuid или /video/uuid
    m = _VOD_PATH.search(path) or _VOD_ALT.search(path)
    if m:
        slug = parts[0] if "videos" in parts else None
        return {"type": "vod", "slug": slug, "id": m.group(1)}

    # Канал (всё остальное)
    reserved = {"video", "categories", "search", "auth", "terms", "privacy"}
    if parts and parts[0].lower() not in reserved:
        return {"type": "channel", "slug": parts[0], "id": None}

    raise ValueError(f"Не удалось распознать Kick-ссылку: {url}")


async def _get_json(session: AsyncSession, path: str) -> dict:
    """GET-запрос к kick.com/api/... с обходом Cloudflare."""
    url = f"{BASE}{path}"
    resp = await session.get(url)
    resp.raise_for_status()
    return resp.json()


async def get_channel_metrics(session: AsyncSession, slug: str) -> dict:
    """
    Получить метрики канала: followers, live_viewers, is_live, title.

    Endpoint: GET kick.com/api/v2/channels/{slug}
    """
    data = await _get_json(session, f"/api/v2/channels/{slug}")
    livestream = data.get("livestream") or {}
    return {
        "channel_id": data.get("id"),
        "slug": data.get("slug", slug),
        "username": (data.get("user") or {}).get("username"),
        "followers": data.get("followers_count"),
        "is_live": bool(livestream.get("is_live")),
        "live_viewers": livestream.get("viewer_count"),
        "title": livestream.get("session_title"),
    }


async def get_vod_metrics(session: AsyncSession, uuid: str) -> dict:
    """
    Получить просмотры VOD (записи стрима).

    Endpoint: GET kick.com/api/v1/video/{uuid}
    """
    data = await _get_json(session, f"/api/v1/video/{uuid}")
    ls = data.get("livestream") or data.get("live_stream") or {}
    source = data.get("source") or ""
    return {
        "uuid": data.get("uuid", uuid),
        "views": data.get("views"),
        "duration": data.get("duration"),
        "title": ls.get("session_title"),
        "created_at": data.get("created_at"),
        "source": source,
    }


async def get_clip_metrics(session: AsyncSession, clip_id: str) -> dict:
    """
    Получить просмотры и лайки клипа.

    Endpoint: GET kick.com/api/v2/clips/{clip_id}
    """
    data = await _get_json(session, f"/api/v2/clips/{clip_id}")
    # Ответ может быть обёрнут в {"clip": {...}}
    c = data.get("clip", data)
    return {
        "clip_id": c.get("id", clip_id),
        "views": c.get("views") or c.get("view_count"),
        "likes": c.get("likes") or c.get("likes_count"),
        "title": c.get("title"),
        "duration": c.get("duration"),
        "creator": (c.get("creator") or {}).get("username"),
    }


async def get_metrics_from_url(url: str) -> KickMetrics:
    """
    Получить все доступные метрики по любой ссылке на Kick.com.

    Для VOD и клипов автоматически подтягиваются фолловеры канала.

    Примеры ссылок:
        https://kick.com/xqc
        https://kick.com/xqc/videos/abcdef01-2345-6789-abcd-ef0123456789
        https://kick.com/xqc/clips/clip_01JGJ...
    """
    info = parse_kick_url(url)
    url_type = info["type"]
    slug = info["slug"]
    resource_id = info["id"]

    result = KickMetrics(url=url, url_type=url_type, slug=slug, resource_id=resource_id)

    async with AsyncSession(impersonate=IMPERSONATE) as session:

        if url_type == "channel":
            ch = await get_channel_metrics(session, slug)
            result.followers = ch["followers"]
            result.is_live = ch["is_live"]
            result.live_viewers = ch["live_viewers"]
            result.title = ch["title"]
            result.extra = ch

        elif url_type == "vod":
            vod = await get_vod_metrics(session, resource_id)
            result.views = vod["views"]
            result.title = vod["title"]
            result.extra = vod

            if slug:
                ch = await get_channel_metrics(session, slug)
                result.followers = ch["followers"]
                result.is_live = ch["is_live"]
                result.live_viewers = ch["live_viewers"]

        elif url_type == "clip":
            clip = await get_clip_metrics(session, resource_id)
            result.views = clip["views"]
            result.likes = clip["likes"]
            result.title = clip["title"]
            result.extra = clip

            if slug:
                ch = await get_channel_metrics(session, slug)
                result.followers = ch["followers"]

    return result


async def main(urls: list):
    for url in urls:
        try:
            m = await get_metrics_from_url(url)
            print(f"\n{'─' * 60}")
            print(f"  URL:        {m.url}")
            print(f"  Тип:        {m.url_type}")
            print(f"  Slug:       {m.slug}")
            if m.followers is not None:
                print(f"  Фолловеры:  {m.followers:,}")
            if m.views is not None:
                print(f"  Просмотры:  {m.views:,}")
            if m.likes is not None:
                print(f"  Лайки:      {m.likes:,}")
            if m.is_live is not None:
                print(f"  Live:       {'🟢 да' if m.is_live else '⚫ нет'}")
            if m.live_viewers is not None:
                print(f"  Зрители:    {m.live_viewers:,}")
            if m.title:
                print(f"  Название:   {m.title}")
            print(f"{'─' * 60}")
        except Exception as e:
            print(f"\n❌ Ошибка для {url}: {e}")


asyncio.run(main(['https://kick.com/bondarenkodima/videos/0f3feebd-01e9-43e1-8951-4c8292c78fe9', 'https://kick.com/bondarenkodima/clips/clip_01KT6HS71GJ7DF4D0JDMTXE4WM']))
