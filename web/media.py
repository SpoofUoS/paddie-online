"""로컬 제조사 로고와 Wikimedia Commons 장비 사진 카탈로그."""

from __future__ import annotations

import html
import io
import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen

from PIL import Image, UnidentifiedImageError


ASSETS = Path(__file__).resolve().parent / "assets"
API = "https://commons.wikimedia.org/w/api.php"
USER_AGENT = "PaddieWebMedia/0.1 (local photo application)"
MAX_MEDIA_BYTES = 3_000_000


class MediaError(ValueError):
    """장비 이미지를 검색하거나 가져올 수 없음."""


@dataclass(frozen=True)
class MediaAsset:
    data: bytes
    title: str
    credit: str
    source: str


@lru_cache(maxsize=1)
def logo_catalog() -> tuple[dict, ...]:
    return tuple(json.loads((ASSETS / "logos.json").read_text(encoding="utf-8")))


def public_logos() -> list[dict[str, str]]:
    return [
        {
            "id": item["id"], "name": item["name"],
            "url": f"/assets/logos/{item['id']}.png",
            "source": "https://commons.wikimedia.org/wiki/" + item["title"].replace(" ", "_"),
        }
        for item in logo_catalog()
    ]


def match_logo(*names: str) -> str | None:
    for name in names:
        value = name.casefold()
        for item in logo_catalog():
            if any(alias.casefold() in value for alias in item["aliases"]):
                return item["id"]
    return None


def logo_path(brand_id: str) -> Path:
    if brand_id not in {item["id"] for item in logo_catalog()}:
        raise MediaError("제조사 로고를 찾을 수 없습니다.")
    path = ASSETS / "logos" / f"{brand_id}.png"
    if not path.is_file():
        raise MediaError("제조사 로고 파일이 없습니다.")
    return path


@lru_cache(maxsize=1)
def equipment_catalog() -> tuple[dict, ...]:
    return tuple(json.loads((ASSETS / "equipment.json").read_text(encoding="utf-8")))


def equipment_image_path(item: dict) -> Path:
    return ASSETS / "equipment" / f"{item['id']}.webp"


def public_equipment(item: dict) -> dict[str, str]:
    source = "https://commons.wikimedia.org/wiki/" + quote(item["title"].replace(" ", "_"), safe="():,-._")
    return {
        "local_id": item["id"], "kind": item["kind"], "name": item["name"], "title": item["title"],
        "thumb": f"/assets/equipment/{item['id']}.webp", "source": source,
        "license": item["license"], "artist": item["artist"],
    }


def _normalized(value: object) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).casefold())


def match_equipment(kind: str, make: str, model: str) -> dict | None:
    if kind not in {"camera", "lens"}:
        return None
    normalized = _normalized(model)
    if not normalized:
        return None
    matches = []
    for item in equipment_catalog():
        if item["kind"] != kind:
            continue
        if any(normalized == _normalized(alias) or (len(_normalized(alias)) >= 6 and normalized.endswith(_normalized(alias))) for alias in item["aliases"]):
            matches.append(item)
    brand = match_logo(model) or match_logo(make)
    preferred = [item for item in matches if item["brand"] == brand]
    if len(preferred) == 1:
        return preferred[0]
    return matches[0] if len(matches) == 1 else None


@lru_cache(maxsize=32)
def get_equipment_image(equipment_id: str, kind: str) -> MediaAsset:
    item = next((entry for entry in equipment_catalog() if entry["id"] == equipment_id and entry["kind"] == kind), None)
    if item is None:
        raise MediaError("장비 이미지 선택이 올바르지 않습니다.")
    path = equipment_image_path(item)
    try:
        data = path.read_bytes()
    except OSError as error:
        raise MediaError("장비 이미지 파일이 없습니다.") from error
    public = public_equipment(item)
    credit = ""
    if item["artist"]:
        license_url = "https://creativecommons.org/licenses/by/" + item["license"].split()[-1]
        credit = f"{item['artist']} · {item['license']} · {public['source']} · {license_url} · resized WebP"
    return MediaAsset(data, item["title"], credit, public["source"])


def _request(url: str, limit: int = MAX_MEDIA_BYTES) -> bytes:
    try:
        with urlopen(Request(url, headers={"User-Agent": USER_AGENT}), timeout=12) as response:
            if urlsplit(response.geturl()).hostname not in {"commons.wikimedia.org", "thumb.wikimedia.org", "upload.wikimedia.org"}:
                raise MediaError("이미지 제공처 주소가 올바르지 않습니다.")
            data = response.read(limit + 1)
            if len(data) > limit:
                raise MediaError("장비 이미지 용량이 너무 큽니다.")
            return data
    except HTTPError as error:
        if error.code == 429:
            raise MediaError("이미지 검색 요청이 제한되었습니다. 잠시 후 다시 시도해 주세요.") from error
        raise MediaError("이미지 제공처에서 응답하지 않았습니다.") from error
    except URLError as error:
        raise MediaError("이미지 제공처에 연결할 수 없습니다.") from error


def _api(params: dict[str, str]) -> dict:
    defaults = {"action": "query", "format": "json", "formatversion": "2"}
    try:
        return json.loads(_request(f"{API}?{urlencode({**defaults, **params})}", 1_500_000))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise MediaError("이미지 검색 결과를 읽을 수 없습니다.") from error


def _plain(value: str, limit: int = 100) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", value)).strip()[:limit]


def _license(info: dict) -> tuple[str, str, bool] | None:
    metadata = info.get("extmetadata", {})
    name = _plain(metadata.get("LicenseShortName", {}).get("value", ""), 40)
    url = metadata.get("LicenseUrl", {}).get("value", "")
    if name in {"Public domain", "CC0"}:
        return name, url, False
    if re.fullmatch(r"CC BY (?:2\.0|2\.5|3\.0|4\.0)", name):
        return name, url, True
    return None


def _media_result(title: str, info: dict) -> dict | None:
    if info.get("mime") not in {"image/jpeg", "image/png", "image/webp"}:
        return None
    thumb = info.get("thumburl", "")
    source = info.get("descriptionurl", "")
    if urlsplit(thumb).hostname not in {"thumb.wikimedia.org", "upload.wikimedia.org"}:
        return None
    if urlsplit(source).hostname != "commons.wikimedia.org":
        return None
    license_info = _license(info)
    if not license_info:
        return None
    license_name, license_url, needs_credit = license_info
    artist = _plain(info.get("extmetadata", {}).get("Artist", {}).get("value", ""))
    if needs_credit and not artist:
        return None
    return {
        "title": title, "thumb": thumb, "source": source,
        "license": license_name, "license_url": license_url,
        "artist": artist, "needs_credit": needs_credit,
    }


@lru_cache(maxsize=64)
def search_media(query: str) -> list[dict]:
    query = query.strip()
    if not 2 <= len(query) <= 80:
        raise MediaError("검색어는 2~80자로 입력해 주세요.")
    data = _api({
        "generator": "search", "gsrsearch": query, "gsrnamespace": "6",
        "gsrlimit": "30", "prop": "imageinfo",
        "iiprop": "url|mime|extmetadata", "iiurlwidth": "450",
    })
    results = []
    tokens = [part.casefold() for part in re.findall(r"[\w]+", query) if len(part) > 2]
    for page in data.get("query", {}).get("pages", []):
        info = (page.get("imageinfo") or [None])[0]
        result = _media_result(page.get("title", ""), info) if info else None
        if result:
            result["score"] = sum(token in result["title"].casefold() for token in tokens)
            results.append(result)
    results.sort(key=lambda item: (-item["score"], item["title"]))
    for item in results:
        item.pop("score")
    return results[:18]


@lru_cache(maxsize=32)
def get_commons_image(title: str) -> MediaAsset:
    if not isinstance(title, str) or not title.startswith("File:") or len(title) > 220:
        raise MediaError("장비 이미지 제목이 올바르지 않습니다.")
    data = _api({
        "titles": title, "prop": "imageinfo",
        "iiprop": "url|mime|extmetadata", "iiurlwidth": "560",
    })
    pages = data.get("query", {}).get("pages", [])
    info = (pages[0].get("imageinfo") or [None])[0] if pages else None
    result = _media_result(pages[0]["title"], info) if info else None
    if not result:
        raise MediaError("사용 가능한 장비 이미지를 찾을 수 없습니다.")
    image_bytes = _request(result["thumb"])
    try:
        with Image.open(io.BytesIO(image_bytes)) as image:
            image.verify()
    except (UnidentifiedImageError, OSError) as error:
        raise MediaError("장비 이미지를 읽을 수 없습니다.") from error
    credit = ""
    if result["needs_credit"]:
        credit = f"{result['artist']} · {result['license']} · {result['source']} · {result['license_url']} · resized in frame"
    return MediaAsset(image_bytes, result["title"], credit, result["source"])
