"""데스크톱 Paddie의 변환·리사이즈·EXIF 프레임을 웹 요청에 적용한다."""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener

from web.media import (
    ASSETS, MediaAsset, MediaError, equipment_catalog, equipment_image_path, get_commons_image,
    get_equipment_image, logo_catalog, logo_path, match_equipment, match_logo,
    public_equipment,
)


ROOT = Path(__file__).resolve().parent.parent
register_heif_opener(thumbnails=False)
MAX_IMAGE_BYTES = 50 * 1024 * 1024
MAX_PIXELS = 152_000_000
Image.MAX_IMAGE_PIXELS = MAX_PIXELS
SUPPORTED_INPUTS = {"JPEG", "MPO", "PNG", "TIFF", "WEBP", "HEIF", "AVIF"}
OUTPUT_FORMATS = {"jpeg": ("JPEG", "jpg"), "png": ("PNG", "png"), "webp": ("WEBP", "webp")}
WEBP_SIZE_LIMITS_MB = {1, 2, 3, 5, 10, 15, 20, 30, 40, 50}
WEBP_QUALITY_STEPS = (100, 90, 85, 80, 77.5, 75, 72.5, 70, 67.5, 65, 62.5, 60, 57.5, 55, 52.5, 50)
WEBP_LOSSY_METHOD = 2
TAGS = {
    "body": 272, "lens": 42036, "focal_f": 41989, "aper": 33437,
    "iso": 34855, "ss": 33434, "mf": 271, "mf_l": 42035,
    "focal": 37386, "ev": 37380, "meter": 37383, "mode": 34850,
    "time": 36867, "cr": 33432, "ar": 315, "wb": 41987,
}


class ProcessingError(ValueError):
    """입력이나 옵션 때문에 이미지를 처리할 수 없음."""


@dataclass(frozen=True)
class Result:
    data: bytes
    extension: str
    width: int
    height: int
    caption: str
    has_exif: bool


def _choice(options: dict, name: str, choices: set[str], default: str) -> str:
    value = options.get(name, default)
    if not isinstance(value, str) or value not in choices:
        raise ProcessingError(f"{name} 옵션이 올바르지 않습니다.")
    return value


def _integer(options: dict, name: str, minimum: int, maximum: int, default: int) -> int:
    value = options.get(name, default)
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ProcessingError(f"{name} 옵션이 범위를 벗어났습니다.")
    return value


def _boolean(options: dict, name: str, default: bool = False) -> bool:
    value = options.get(name, default)
    if not isinstance(value, bool):
        raise ProcessingError(f"{name} 옵션이 올바르지 않습니다.")
    return value


def _color(options: dict, name: str, default: str) -> str:
    value = options.get(name, default)
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise ProcessingError(f"{name} 색상이 올바르지 않습니다.")
    return value


@lru_cache(maxsize=1)
def _model_map() -> tuple[tuple[str, str], ...]:
    with (ROOT / "resources/data/model_map.csv").open(encoding="utf-8", newline="") as source:
        return tuple((row["Find"], row["Replace"]) for row in csv.DictReader(source))


def _model_name(value: object, make: str = "", style: str = "official") -> str:
    model = str(value).strip()
    for old, new in _model_map():
        if old in model:
            model = model.replace(old, new)
            break
    brand = match_logo(make, str(value))
    if brand == "sony":
        return re.sub(r"^A(?=\d)", "α", model)
    if brand == "nikon" and style == "nickname":
        return re.sub(r"(?<![A-Za-z0-9])Z(?=[\s\dFf])", "ℤ", model, count=1)
    return model


def _equipment_labels(exif: dict[int, object], options: dict) -> dict[str, tuple[str | None, str]]:
    style = _choice(options, "name_style", {"official", "nickname"}, "official")
    labels = {}
    for kind in ("camera", "lens"):
        override = options.get(f"{kind}_alias", "")
        if not isinstance(override, str) or len(override) > 80 or any(ord(char) < 32 for char in override):
            raise ProcessingError("장비 별칭은 한 줄, 80자 이하여야 합니다.")
        raw = str(exif.get(TAGS["body" if kind == "camera" else "lens"], "")).strip()
        make_tag = "mf" if kind == "camera" else "mf_l"
        make = str(exif.get(TAGS[make_tag], "")).strip()
        found = match_equipment(kind, make, raw) if raw else None
        brand = found["brand"] if found else match_logo(raw, make)
        if kind == "lens" and not brand:
            brand = match_logo(str(exif.get(TAGS["mf"], "")))
        official = found["name"] if found else _model_name(raw, make or str(exif.get(TAGS["mf"], ""))) if kind == "camera" else raw
        informal = _model_name(raw, make or str(exif.get(TAGS["mf"], "")), "nickname") if kind == "camera" else " ".join(raw.replace("|", " ").split())
        if kind == "lens" and brand == "nikon":
            informal = re.sub(r"(?<![A-Za-z0-9])Z(?=[\s\dFf])", "ℤ", informal, count=1)
        name = (override.strip() or informal) if style == "nickname" else official
        prefix = next((item["name"] for item in logo_catalog() if item["id"] == brand), "")
        if prefix and name.casefold().startswith(prefix.casefold() + " "):
            name = name[len(prefix) + 1:]
        if name:
            labels[kind] = (brand, name)
    return labels


def _metadata(image: Image.Image) -> dict[int, object]:
    exif = image.getexif()
    values = dict(exif.items())
    for ifd in (34665, 34853):
        try:
            values.update(exif.get_ifd(ifd))
        except (KeyError, TypeError, ValueError):
            continue
    return values


def _number(value: object) -> float | None:
    try:
        number = float(value)
        return number if abs(number) < float("inf") else None
    except (TypeError, ValueError, OverflowError, ZeroDivisionError):
        return None


def _caption_values(exif: dict[int, object]) -> dict[str, str]:
    values = {key: str(exif[tag]).strip() for key, tag in TAGS.items() if exif.get(tag) is not None}
    if values.get("body"):
        values["body"] = _model_name(values["body"], values.get("mf", ""))
    for key in ("focal", "focal_f"):
        number = _number(exif.get(TAGS[key]))
        if number is not None:
            values[key] = f"{number:g}mm"
    aperture = _number(exif.get(TAGS["aper"]))
    if aperture is not None:
        values["aper"] = f"F/{aperture:g}"
    if values.get("iso"):
        values["iso"] = f"ISO {values['iso']}"
    shutter = _number(exif.get(TAGS["ss"]))
    if shutter is not None:
        values["ss"] = f"1/{round(1 / shutter)}s" if 0 < shutter < 0.3 else f"{shutter:g}s"
    exposure = _number(exif.get(TAGS["ev"]))
    if exposure is not None:
        values["ev"] = f"{exposure:+g} ev"
    return values


def _caption(options: dict, exif: dict[int, object]) -> str:
    values = _caption_values(exif)
    labels = _equipment_labels(exif, options)
    for kind, key in (("camera", "body"), ("lens", "lens")):
        if kind in labels:
            values[key] = labels[kind][1]
    template = options.get("caption", "")
    if not isinstance(template, str) or len(template) > 400:
        raise ProcessingError("캡션은 400자 이하여야 합니다.")
    if template.strip():
        return re.sub(r"\{([a-z_]+)\}", lambda match: values.get(match.group(1), ""), template).strip()
    first = " · ".join(values[key] for key in ("body", "lens") if values.get(key))
    metric_keys = () if options.get("metrics_style", "icons") == "icons" else ("focal_f", "aper", "iso", "ss")
    second = "   ".join(values[key] for key in metric_keys if values.get(key))
    return "\n".join(line for line in (first, second) if line) or "촬영 정보 없음"


def _resize(image: Image.Image, options: dict) -> Image.Image:
    if not _boolean(options, "resize"):
        return image
    axis = _choice(options, "resize_axis", {"width", "height", "long", "short"}, "long")
    target = _integer(options, "resize_size", 64, 12000, 3000)
    width, height = image.size
    base = {"width": width, "height": height, "long": max(width, height), "short": min(width, height)}[axis]
    scale = target / base
    size = (max(1, round(width * scale)), max(1, round(height * scale)))
    if size[0] * size[1] > MAX_PIXELS:
        raise ProcessingError("리사이즈 결과가 너무 큽니다.")
    return image.resize(size, Image.Resampling.LANCZOS)


def _font(size: int, text: str, weight: str = "bold") -> ImageFont.FreeTypeFont:
    candidates: list[Path | tuple[Path, int]] = [ROOT / f"resources/fonts/barlow/barlow-{weight}.ttf"]
    if "ℤ" in text:
        candidates = [
            ROOT / "resources/fonts/browser/PaddieSans.ttf",
            Path("/Library/Fonts/Arial Unicode.ttf"),
            Path("/System/Library/Fonts/Supplemental/Arial Unicode.ttf"),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
            Path("C:/Windows/Fonts/cambria.ttc"),
            *candidates,
        ]
    elif any(ord(char) > 127 for char in text):
        apple_index = {"medium": 2, "semibold": 4}.get(weight, 6)
        candidates = [
            ROOT / "resources/fonts/browser/PaddieSans.ttf",
            (Path("/System/Library/Fonts/AppleSDGothicNeo.ttc"), apple_index),
            Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"),
            Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc"),
            Path("/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf"),
            Path("C:/Windows/Fonts/malgunbd.ttf"),
            *candidates,
        ]
    for candidate in candidates:
        path, index = candidate if isinstance(candidate, tuple) else (candidate, 0)
        if path.is_file():
            return ImageFont.truetype(str(path), size, index=index)
    return ImageFont.load_default(size=size)


def _fit_font(draw: ImageDraw.ImageDraw, text: str, width: int, height: int) -> ImageFont.ImageFont:
    lines = text.splitlines() or [text]
    for size in range(max(12, min(220, height // max(2, len(lines) * 2))), 11, -3):
        font = _font(size, text)
        line_height = max(draw.textbbox((0, 0), line or " ", font=font)[3] for line in lines)
        if max(draw.textlength(line, font=font) for line in lines) <= width and line_height * len(lines) * 1.45 <= height:
            return font
    return _font(12, text)


def _z_stroke(font: ImageFont.ImageFont, text: str) -> int:
    if "ℤ" not in text or str(getattr(font, "path", "")).endswith("PaddieSans.ttf"):
        return 0
    return max(1, round(font.size * .05))


def _draw_caption(image: Image.Image, text: str, box: tuple[int, int, int, int], color: str, align: str) -> None:
    draw = ImageDraw.Draw(image)
    left, top, right, bottom = box
    font = _fit_font(draw, text, right - left, bottom - top)
    lines = text.splitlines() or [text]
    spacing = max(2, round(font.size * 0.3))
    heights = [draw.textbbox((0, 0), line or " ", font=font)[3] for line in lines]
    y = top + max(0, (bottom - top - sum(heights) - spacing * (len(lines) - 1)) // 2)
    for line, line_height in zip(lines, heights):
        length = draw.textlength(line, font=font)
        x = left if align == "left" else right - length if align == "right" else (left + right - length) / 2
        stroke = _z_stroke(font, line)
        draw.text((x, y), line, font=font, fill=color, stroke_width=stroke, stroke_fill=color)
        y += line_height + spacing


@lru_cache(maxsize=96)
def _logo_image(brand: str, size: int) -> Image.Image:
    try:
        with Image.open(logo_path(brand)) as source:
            return ImageOps.contain(
                source.convert("RGBA"), (round(size * 3), round(size * .9)), Image.Resampling.LANCZOS,
            )
    except (OSError, MediaError) as error:
        raise ProcessingError("제조사 로고를 읽을 수 없습니다.") from error


def _draw_logo(canvas: Image.Image, brand: str, x: float, center_y: float, size: int) -> int:
    logo = _logo_image(brand, size)
    left, top = round(x), round(center_y - logo.height / 2)
    sample = canvas.getpixel((min(max(left, 0), canvas.width - 1), min(max(top, 0), canvas.height - 1)))
    if sum(sample[:3]) / 3 < 110:
        pad = max(3, logo.height // 12)
        ImageDraw.Draw(canvas).rounded_rectangle(
            (left - pad, top - pad, left + logo.width + pad, top + logo.height + pad),
            radius=pad, fill="#ffffff",
        )
    canvas.paste(logo, (left, top), logo)
    return logo.width


def _equipment_assets(options: dict, exif: dict[int, object]) -> list[MediaAsset]:
    assets = []
    for kind in ("camera", "lens"):
        title = options.get(f"media_{kind}", "")
        if not isinstance(title, str) or len(title) > 220:
            raise ProcessingError("장비 이미지 선택이 올바르지 않습니다.")
        choice = _choice(options, f"equipment_{kind}", {"auto", "none", *(item["id"] for item in equipment_catalog() if item["kind"] == kind)}, "auto")
        model = str(exif.get(TAGS["body" if kind == "camera" else "lens"], ""))
        make = str(exif.get(TAGS["mf" if kind == "camera" else "mf_l"], "")) or str(exif.get(TAGS["mf"], ""))
        match = match_equipment(kind, make, model) if choice == "auto" else None
        try:
            if title:
                asset = get_commons_image(title)
            elif choice not in {"auto", "none"}:
                asset = get_equipment_image(choice, kind)
            elif match:
                asset = get_equipment_image(match["id"], kind)
            else:
                asset = None
        except MediaError as error:
            raise ProcessingError(str(error)) from error
        if asset:
            assets.append(asset)
    return assets


def _draw_equipment(canvas: Image.Image, assets: list[MediaAsset], box: tuple[int, int, int, int]) -> int:
    if not assets:
        return 0
    left, top, right, bottom = box
    side = min(round(canvas.width * .055), round((bottom - top) * .84))
    if side < 24:
        return 0
    gap = max(6, side // 8)
    used = len(assets) * side + len(assets) * gap
    for index, asset in enumerate(assets):
        with Image.open(io.BytesIO(asset.data)) as source:
            tile = ImageOps.contain(source.convert("RGB"), (side, side), Image.Resampling.LANCZOS)
            x = left + index * (side + gap) + (side - tile.width) // 2
            y = top + (bottom - top - tile.height) // 2
            canvas.paste(tile, (x, y))
    return used


def _metric_values(exif: dict[int, object]) -> list[tuple[str, str]]:
    values = _caption_values(exif)
    focal = values.get("focal_f") or values.get("focal")
    return [
        (key, value.removeprefix("ISO ") if key == "iso" else value)
        for key, value in (("focal", focal), ("aper", values.get("aper")), ("ss", values.get("ss")), ("iso", values.get("iso")))
        if value
    ]


def _equipment_icon_mask(name: str, size: int) -> Image.Image:
    mask = Image.new("L", (240, 240))
    draw = ImageDraw.Draw(mask)
    if name == "camera":
        draw.rounded_rectangle((24, 79, 216, 183), radius=22, outline=255, width=16)
        draw.line(((77, 79), (91, 55), (148, 55), (163, 79)), fill=255, width=16, joint="curve")
        draw.rounded_rectangle((176, 62, 202, 83), radius=5, fill=255)
        draw.ellipse((79, 91, 161, 173), outline=255, width=16)
        draw.ellipse((105, 117, 135, 147), outline=255, width=11)
        draw.ellipse((185, 106, 195, 116), fill=255)
    else:
        draw.line(((54, 73), (175, 62)), fill=255, width=16)
        draw.line(((54, 167), (175, 178)), fill=255, width=16)
        draw.line((54, 73, 54, 167), fill=255, width=16)
        draw.line((31, 89, 54, 89), fill=255, width=14)
        draw.line((31, 151, 54, 151), fill=255, width=14)
        draw.line((31, 89, 31, 151), fill=255, width=14)
        draw.line((87, 70, 87, 170), fill=255, width=14)
        draw.line((121, 67, 121, 173), fill=255, width=14)
        draw.ellipse((156, 58, 216, 182), outline=255, width=16)
        draw.ellipse((173, 80, 199, 160), outline=255, width=11)
    return mask.resize((size, size), Image.Resampling.LANCZOS)


@lru_cache(maxsize=64)
def _icon_mask(name: str, size: int) -> Image.Image:
    if name in {"camera", "lens"}:
        return _equipment_icon_mask(name, size)
    names = {"focal": "angle", "aper": "aperture", "ss": "clock", "iso": "square-rounded"}
    with Image.open(ASSETS / "icons" / f"{names[name]}.png") as source:
        alpha = source.getchannel("A")
        bounds = alpha.getbbox()
        mask = alpha.resize((size, size), Image.Resampling.LANCZOS)
        shift = round((source.height - bounds[1] - bounds[3]) * size / (2 * source.height)) if bounds else 0
        if shift:
            centered = Image.new("L", (size, size))
            centered.paste(mask, (0, shift))
            return centered
        return mask


def _metric_geometry(canvas: Image.Image, metrics: list[tuple[str, str]]) -> tuple[int, ImageFont.ImageFont, list[float], float]:
    size = max(16, round(canvas.width * .021))
    font = _font(max(13, round(size * .76)), " ".join(value for _, value in metrics), "medium")
    draw = ImageDraw.Draw(canvas)
    gap = round(size * .55)
    widths = [size + round(size * .15) + draw.textlength(value, font=font) for _, value in metrics]
    total = sum(widths) + gap * max(0, len(widths) - 1)
    return size, font, widths, total


def _draw_metrics(canvas: Image.Image, metrics: list[tuple[str, str]], box: tuple[int, int, int, int], color: str, align: str = "right") -> None:
    if not metrics:
        return
    draw = ImageDraw.Draw(canvas)
    left, top, right, bottom = box
    size, font, widths, total = _metric_geometry(canvas, metrics)
    gap = round(size * .55)
    x = left + (right - left - total) / 2 if align == "center" else right - total if total <= right - left else left
    y = top + (bottom - top - size) / 2
    for (key, value), width in zip(metrics, widths):
        mask = _icon_mask(key, size)
        canvas.paste(Image.new("RGB", (size, size), color), (round(x), round(y)), mask)
        if key == "iso":
            badge_font = _font(max(9, round(size * .37)), "ISO", "medium")
            draw.text((x + size / 2, y + size / 2), "ISO", font=badge_font, fill=color, anchor="mm")
        draw.text((x + size * 1.15, y + size / 2), value, font=font, fill=color, anchor="lm")
        x += width + gap


def _identity_groups(options: dict, exif: dict[int, object]) -> list[tuple[str, str | None, str]]:
    labels = _equipment_labels(exif, options)
    logo = _choice(options, "logo", {"auto", "none", *(item["id"] for item in logo_catalog())}, "auto")
    if "camera" not in labels and logo not in {"auto", "none"}:
        labels = {"camera": (logo, "기종 정보 없음"), **labels}
    camera_brand = labels.get("camera", (None, ""))[0]
    shown_camera = camera_brand if logo == "auto" else None if logo == "none" or "camera" not in labels else logo
    groups = []
    for kind in ("camera", "lens"):
        if kind not in labels:
            continue
        brand, name = labels[kind]
        shown_brand = shown_camera if kind == "camera" else brand if logo != "none" and brand != shown_camera else None
        groups.append((kind, shown_brand, name))
    return groups


def _identity_geometry(canvas: Image.Image, groups: list[tuple[str, str | None, str]], size: int) -> tuple[list[float], float]:
    draw = ImageDraw.Draw(canvas)
    gap = max(4, round(size * .24))
    widths = []
    for _, brand, name in groups:
        font = _font(max(12, round(size * .8)), name, "semibold")
        logo_width = _logo_image(brand, size).width + gap if brand else 0
        widths.append(size + gap + logo_width + draw.textlength(name, font=font))
    total = sum(widths) + max(0, len(widths) - 1) * round(size * .8)
    return widths, total


def _draw_identity(canvas: Image.Image, groups: list[tuple[str, str | None, str]], x: float, center_y: float, size: int, color: str) -> None:
    draw = ImageDraw.Draw(canvas)
    gap = max(4, round(size * .24))
    group_gap = round(size * .8)
    widths, _ = _identity_geometry(canvas, groups, size)
    for (kind, brand, name), width in zip(groups, widths):
        mask = _icon_mask(kind, size)
        canvas.paste(Image.new("RGB", (size, size), color), (round(x), round(center_y - size / 2)), mask)
        cursor = x + size + gap
        if brand:
            cursor += _draw_logo(canvas, brand, cursor, center_y, size) + gap
        font = _font(max(12, round(size * .8)), name, "semibold")
        stroke = _z_stroke(font, name)
        draw.text((cursor, center_y), name, font=font, fill=color, anchor="lm", stroke_width=stroke, stroke_fill=color)
        x += width + group_gap


def _fit_identity_labels(canvas: Image.Image, groups: list[tuple[str, str | None, str]], size: int, width: int) -> list[tuple[str, str | None, str]]:
    blank = [(kind, brand, "") for kind, brand, _ in groups]
    available = max(0, width - _identity_geometry(canvas, blank, size)[1])
    if not groups:
        return groups
    draw = ImageDraw.Draw(canvas)
    fonts = [_font(max(12, round(size * .8)), name, "semibold") for _, _, name in groups]
    lengths = [draw.textlength(group[2], font=font) for group, font in zip(groups, fonts)]
    caps = [min(length, available / len(groups)) for length in lengths]
    spare = max(0, available - sum(caps))
    for index, length in enumerate(lengths):
        extra = min(spare, length - caps[index])
        caps[index] += extra
        spare -= extra
    fitted = []
    for (kind, brand, name), cap, font in zip(groups, caps, fonts):
        if draw.textlength(name, font=font) > cap:
            while name and draw.textlength(name + "…", font=font) > cap:
                name = name[:-1]
            name += "…" if name else ""
        fitted.append((kind, brand, name))
    return fitted


def _draw_identity_row(canvas: Image.Image, groups: list[tuple[str, str | None, str]], metrics: list[tuple[str, str]], box: tuple[int, int, int, int], color: str, style: str) -> None:
    left, top, right, bottom = box
    size = max(16, round(canvas.width * .021))
    metric_text = " · ".join(value for _, value in metrics) if style == "text" else ""
    metric_font = _font(max(13, round(size * .76)), metric_text, "medium")
    metric_width = ImageDraw.Draw(canvas).textlength(metric_text, font=metric_font) if style == "text" else _metric_geometry(canvas, metrics)[3] if metrics else 0
    group_width = _identity_geometry(canvas, groups, size)[1]
    gap = round(size * .8) if groups and metric_width else 0
    while size > 16 and group_width + metric_width + gap > right - left:
        size -= 2
        group_width = _identity_geometry(canvas, groups, size)[1]
        gap = round(size * .8) if groups and metric_width else 0
    if group_width > right - left:
        groups = _fit_identity_labels(canvas, groups, size, right - left)
        group_width = _identity_geometry(canvas, groups, size)[1]
    if group_width + metric_width + gap > right - left:
        split = top + (bottom - top) // 2
        if groups:
            _draw_identity(canvas, groups, left + max(0, (right - left - group_width) / 2), (top + split) / 2, size, color)
        metric_box = (left, split, right, bottom)
        metric_align = "center"
    else:
        start = left + (right - left - group_width - metric_width - gap) / 2
        _draw_identity(canvas, groups, start, (top + bottom) / 2, size, color)
        metric_box = (round(start + group_width + gap), top, round(start + group_width + gap + metric_width), bottom)
        metric_align = "right"
    if style == "icons":
        _draw_metrics(canvas, metrics, metric_box, color, metric_align)
    elif metric_text:
        text_x = metric_box[0] + (metric_box[2] - metric_box[0] - metric_width) / 2 if metric_align == "center" else metric_box[0]
        ImageDraw.Draw(canvas).text((text_x, (metric_box[1] + metric_box[3]) / 2), metric_text, font=metric_font, fill=color, anchor="lm")


def _draw_credits(canvas: Image.Image, credits: list[str], box: tuple[int, int, int, int], color: str) -> None:
    if not credits:
        return
    draw = ImageDraw.Draw(canvas)
    left, top, right, bottom = box
    size = max(9, round(canvas.width * .0072))
    path = ROOT / "resources/fonts/barlow/barlow-regular.ttf"
    for credit in credits:
        while size > 8 and draw.textlength(credit, font=ImageFont.truetype(str(path), size)) > right - left:
            size -= 1
        font = ImageFont.truetype(str(path), size)
        width = draw.textlength(credit, font=font)
        draw.text((right - width, top), credit, font=font, fill=color)
        top += max(size + 3, (bottom - box[1]) // len(credits))


def _decorate_frame(canvas: Image.Image, options: dict, caption: str, exif: dict[int, object], box: tuple[int, int, int, int], color: str, align: str) -> None:
    style = _choice(options, "metrics_style", {"text", "icons"}, "icons")
    metrics = _metric_values(exif) if style == "icons" else []
    groups = _identity_groups(options, exif)
    if options.get("caption", "").strip():
        width = _metric_geometry(canvas, metrics)[3] if metrics else 0
        left, top, right, bottom = box
        gap = round(canvas.width * .015) if metrics else 0
        if width + gap < (right - left) * .7:
            _draw_caption(canvas, caption, (left, top, round(right - width - gap), bottom), color, align)
            _draw_metrics(canvas, metrics, (round(right - width), top, right, bottom), color)
        else:
            _draw_caption(canvas, caption, box, color, align)
        return
    if not groups and not metrics:
        _draw_caption(canvas, caption, box, color, align)
        return
    _draw_identity_row(canvas, groups, metrics or _metric_values(exif), box, color, style)


def _frame(image: Image.Image, options: dict, caption: str, exif: dict[int, object]) -> Image.Image:
    layout = _choice(options, "frame_layout", {"none", "bottom", "full", "square", "four-five"}, "bottom")
    background = _color(options, "background", "#ffffff")
    foreground = _color(options, "foreground", "#202020")
    align = _choice(options, "align", {"left", "center", "right"}, "center")
    photo = image.convert("RGBA") if image.mode == "RGBA" else image.convert("RGB")
    if layout in {"square", "four-five"}:
        width, height = (1440, 1440) if layout == "square" else (1080, 1350)
        margin = round(width * 0.045)
        caption_height = round(height * 0.09)
        area = (width - 2 * margin, height - caption_height - 2 * margin)
        fitted = ImageOps.contain(photo, area, Image.Resampling.LANCZOS)
        x = (width - fitted.width) // 2
        y = margin + (area[1] - fitted.height) // 2
        canvas = Image.new("RGB", (width, height), background)
        canvas.paste(fitted, (x, y), fitted if fitted.mode == "RGBA" else None)
        box = (margin, height - caption_height, width - margin, height - margin // 2)
    else:
        width, height = photo.size
        side = max(0, round(max(width, height) * 0.04)) if layout == "full" else 0
        top = side
        footer = max(75, round(max(width, height) * 0.063)) if layout != "none" else 0
        canvas = Image.new("RGB", (width + side * 2, height + top + footer), background)
        canvas.paste(photo, (side, top), photo if photo.mode == "RGBA" else None)
        if layout == "none":
            overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
            overlay_height = max(95, round(max(width, height) * .1))
            ImageDraw.Draw(overlay).rectangle((0, max(0, height - overlay_height), width, height), fill=(0, 0, 0, 150))
            canvas = Image.alpha_composite(canvas.convert("RGBA"), overlay).convert("RGB")
            foreground = "#ffffff"
            box = (round(width * 0.04), height - overlay_height, round(width * 0.96), height)
        else:
            box = (side + round(width * 0.04), top + height, side + round(width * 0.96), canvas.height)
    _decorate_frame(canvas, options, caption, exif, box, foreground, align)
    return canvas


def _read_image(raw: bytes) -> tuple[Image.Image, dict[int, object], bytes | None, bytes | None]:
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_IMAGE_BYTES:
        raise ProcessingError("이미지는 50MB 이하여야 합니다.")
    try:
        with Image.open(io.BytesIO(raw)) as source:
            if source.format not in SUPPORTED_INPUTS:
                raise ProcessingError("JPG, PNG, TIFF, WebP, HEIF/HEIC/HIF, AVIF 파일을 선택해 주세요.")
            if source.format == "MPO":
                source.seek(0)
            if source.width * source.height > MAX_PIXELS:
                raise ProcessingError("이미지 해상도가 너무 큽니다.")
            values = _metadata(source)
            original_exif = source.getexif().tobytes() if source.getexif() else None
            icc = source.info.get("icc_profile")
            image = ImageOps.exif_transpose(source)
            image.load()
            normalized_exif = image.getexif()
            if not normalized_exif and original_exif:
                normalized_exif = Image.Exif()
                normalized_exif.load(original_exif)
                if 274 in normalized_exif:
                    del normalized_exif[274]
            exif_bytes = normalized_exif.tobytes() if normalized_exif else None
    except ProcessingError:
        raise
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, EOFError, RuntimeError, SyntaxError, ValueError) as error:
        raise ProcessingError("이미지를 읽을 수 없습니다.") from error
    return image, values, exif_bytes, icc


def inspect_image(raw: bytes) -> dict[str, object]:
    _, exif, _, _ = _read_image(raw)
    values = _caption_values(exif)
    labels = _equipment_labels(exif, {"name_style": "official"})
    nicknames = _equipment_labels(exif, {"name_style": "nickname"})
    make = values.get("mf", "")
    lens_make = values.get("mf_l", "") or make
    camera = match_equipment("camera", make, str(exif.get(TAGS["body"], "")))
    lens = match_equipment("lens", lens_make, str(exif.get(TAGS["lens"], "")))
    return {
        "body": labels.get("camera", (None, values.get("body", "")))[1], "body_raw": str(exif.get(TAGS["body"], "")),
        "lens": labels.get("lens", (None, values.get("lens", "")))[1],
        "camera_nickname": nicknames.get("camera", (None, ""))[1],
        "lens_nickname": nicknames.get("lens", (None, ""))[1],
        "make": make, "lens_make": values.get("mf_l", ""),
        "logo": match_logo(values.get("mf", ""), str(exif.get(TAGS["body"], ""))),
        "camera_asset": public_equipment(camera) if camera and equipment_image_path(camera).is_file() else None,
        "lens_asset": public_equipment(lens) if lens and equipment_image_path(lens).is_file() else None,
        "has_exif": bool(exif),
    }


def _encode_image(image: Image.Image, pil_format: str, save_options: dict[str, object]) -> bytes:
    output = io.BytesIO()
    try:
        image.save(output, format=pil_format, **save_options)
    except (OSError, ValueError) as error:
        raise ProcessingError("이미지를 저장할 수 없습니다. 옵션을 확인해 주세요.") from error
    return output.getvalue()


def _webp_under_limit(image: Image.Image, save_options: dict[str, object], limit_bytes: int) -> bytes:
    if save_options["lossless"]:
        data = _encode_image(image, "WEBP", save_options)
        if len(data) > limit_bytes:
            raise ProcessingError("무손실 WebP가 용량 제한을 넘습니다. 무손실을 끄거나 제한을 늘려 주세요.")
        return data
    for quality in WEBP_QUALITY_STEPS:
        candidate = _encode_image(image, "WEBP", {**save_options, "quality": quality})
        if len(candidate) <= limit_bytes:
            return candidate
    raise ProcessingError("품질 50에서도 용량 제한을 지킬 수 없습니다. 장축이나 메타데이터를 줄이거나 제한을 늘려 주세요.")


def process_image(raw: bytes, options: dict) -> Result:
    if not isinstance(options, dict):
        raise ProcessingError("옵션 형식이 올바르지 않습니다.")
    mode = _choice(options, "mode", {"webp", "frame"}, "frame")
    quality = _integer(options, "quality", 1, 100, 92)
    size_limit_mb = _integer(options, "size_limit_mb", 1, 50, 5)
    if size_limit_mb not in WEBP_SIZE_LIMITS_MB:
        raise ProcessingError("WebP 용량 제한은 지정된 값 중에서 선택해 주세요.")
    image, values, exif_bytes, icc = _read_image(raw)

    image = _resize(image, options)
    caption = _caption(options, values) if mode == "frame" else ""
    if mode == "frame":
        image = _frame(image, options, caption, values)
    output = "webp" if mode == "webp" else _choice(options, "format", set(OUTPUT_FORMATS), "webp")
    pil_format, extension = OUTPUT_FORMATS[output]
    if output == "jpeg" and image.mode != "RGB":
        image = image.convert("RGB")
    elif image.mode not in {"RGB", "RGBA"}:
        image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
    save_options: dict[str, object] = {}
    if output in {"jpeg", "webp"}:
        save_options["quality"] = quality
    if output == "webp":
        save_options["lossless"] = _boolean(options, "lossless")
        save_options["exact"] = _boolean(options, "exact")
        if save_options["lossless"]:
            save_options["quality"] = 100
        else:
            save_options["method"] = WEBP_LOSSY_METHOD
    if _boolean(options, "keep_exif") and exif_bytes:
        save_options["exif"] = exif_bytes
    if _boolean(options, "keep_icc") and icc:
        save_options["icc_profile"] = icc
    data = (
        _webp_under_limit(image, save_options, size_limit_mb * 1_000_000)
        if output == "webp" else _encode_image(image, pil_format, save_options)
    )
    return Result(data, extension, image.width, image.height, caption, bool(values))
