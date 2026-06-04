import re
from dataclasses import dataclass
from dataclasses import field
from urllib.parse import urlparse, parse_qs

from kickapi import KickAPI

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
    """Разбирает ссылку Kick.com и возвращает тип + slug + id."""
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

    # Канал
    reserved = {"video", "categories", "search", "auth", "terms", "privacy"}
    if parts and parts[0].lower() not in reserved:
        return {"type": "channel", "slug": parts[0], "id": None}

    raise ValueError(f"Не удалось распознать Kick-ссылку: {url}")


def get_metrics_from_url(url: str) -> KickMetrics:
    """
    Получить метрики по ссылке на Kick.com (синхронно через KickApi).

    Поддерживаемые ссылки:
        https://kick.com/xqc
        https://kick.com/xqc/videos/abcdef01-2345-6789-abcd-ef0123456789
        https://kick.com/xqc/clips/clip_01JGJ...
    """
    info = parse_kick_url(url)
    url_type = info["type"]
    slug = info["slug"]
    resource_id = info["id"]

    result = KickMetrics(url=url, url_type=url_type, slug=slug, resource_id=resource_id)
    api = KickAPI()

    if url_type == "channel":
        # Получить данные канала
        ch = api.channel(slug)
        result.followers = ch.followers
        result.title = f"{ch.username}'s channel"
        result.extra = {
            "username": ch.username,
            "channel_id": ch.id,
            "avatar": ch.avatar,
            "bio": ch.bio,
        }

    elif url_type == "vod":
        # Получить VOD (видео)
        video = api.video(resource_id)
        result.views = video.views
        result.title = video.title
        result.extra = {
            "duration": video.duration,
            "created_at": video.created_at,
            "language": getattr(video, "language", None),
        }

        # И фолловеры канала
        if video.channel:
            channel = api.channel(video.channel.username)
            result.followers = channel.followers
            slug = video.channel.username
            result.slug = slug

    elif url_type == "clip":
        # Получить клип
        clip = api.clip(resource_id)
        result.views = getattr(clip, "views", None) or getattr(clip, "view_count", None)
        result.likes = getattr(clip, "likes", None) or getattr(clip, "likes_count", None)
        result.title = clip.title
        result.extra = {
            "duration": getattr(clip, "duration", None),
            "created_at": getattr(clip, "created_at", None),
        }
        
        # Фолловеры из канала, если связан
        if hasattr(clip, "channel") and clip.channel:
            result.followers = clip.channel.followers
            result.slug = clip.channel.username

    return result


def main(urls: list):
    for url in urls:
        try:
            m = get_metrics_from_url(url)
            print(f"\n{'─' * 60}")
            print(f"  URL:        {m.url}")
            print(f"  Тип:        {m.url_type}")
            if m.slug:
                print(f"  Канал:      {m.slug}")
            if m.followers is not None:
                print(f"  Фолловеры:  {m.followers:,}")
            if m.views is not None:
                print(f"  Просмотры:  {m.views:,}")
            if m.likes is not None:
                print(f"  Лайки:      {m.likes:,}")
            if m.title:
                print(f"  Название:   {m.title}")
            if m.extra:
                print(f"  Дополнительно: {m.extra}")
            print(f"{'─' * 60}")
        except Exception as e:
            print(f"\n❌ Ошибка для {url}: {type(e).__name__}: {e}")


main(['https://kick.com/bondarenkodima/videos/0f3feebd-01e9-43e1-8951-4c8292c78fe9', 'https://kick.com/bondarenkodima/clips/clip_01KT6HS71GJ7DF4D0JDMTXE4WM'])
