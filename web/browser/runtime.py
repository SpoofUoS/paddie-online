"""기존 처리기를 브라우저 Worker의 메모리에서 실행한다."""

import io
import json

import pillow_heif
from PIL import Image

from web import processor


def _native_avif(raw, rgba, width, height, options):
    metadata = pillow_heif.open_heif(io.BytesIO(raw))
    if metadata.size != (width, height) or width * height > processor.MAX_PIXELS:
        raise processor.ProcessingError("AVIF 해상도나 방향 정보를 확인할 수 없습니다.")
    image = Image.frombytes("RGBA", (width, height), bytes(rgba))
    image.info.update({key: value for key, value in metadata.info.items() if key in {"exif", "icc_profile"}})
    if options.get("exact") and image.getchannel("A").getextrema()[0] < 255:
        image.close()
        raise processor.ProcessingError("투명한 AVIF는 원본 투명 영역의 색상을 보장할 수 없습니다. 투명 영역 색상 보존을 끄세요.")
    values = processor._metadata(image)
    exif = image.getexif()
    return image, values, exif.tobytes() if exif else None, image.info.get("icc_profile")


def dispatch(kind, raw, settings, rgba, width, height):
    reader = processor._read_image
    image = None
    try:
        options = json.loads(settings)
        if not isinstance(options, dict):
            raise processor.ProcessingError("옵션 형식이 올바르지 않습니다.")
        raw = bytes(raw)
        if not raw or len(raw) > processor.MAX_IMAGE_BYTES:
            raise processor.ProcessingError("이미지는 50MB 이하여야 합니다.")
        if width and height:
            decoded = _native_avif(raw, rgba, width, height, options)
            image = decoded[0]
            processor._read_image = lambda _raw: decoded
        if kind == "inspect":
            return processor.inspect_image(raw)
        result = processor.process_image(raw, options)
        return {"data": result.data, "extension": result.extension, "width": result.width, "height": result.height}
    except MemoryError:
        return {"error": "이 기기의 메모리가 부족합니다. 다른 탭을 닫거나 더 작은 사진으로 다시 시도해 주세요.", "fatal": True}
    except (processor.ProcessingError, ValueError) as error:
        return {"error": str(error), "fatal": False}
    finally:
        processor._read_image = reader
        if image is not None:
            image.close()
