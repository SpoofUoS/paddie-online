"""브라우저 검증에 쓸 합성 사진과 기존 처리기의 기대 결과를 만든다."""

import io
import json
import sys
from pathlib import Path

from PIL import Image, ImageCms
from PIL.TiffImagePlugin import IFDRational
from pillow_heif import register_heif_opener

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from web.processor import process_image


def fixtures(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    register_heif_opener(thumbnails=False)
    exif = Image.Exif()
    exif.update({271: "SONY", 272: "ILCE-7CM2", 42036: "FE 24mm F1.4 GM", 33437: IFDRational(14, 10), 34855: 200})
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    image = Image.new("RGB", (640, 480), "#567d9a")
    for name, fmt in [("sample.jpg", "JPEG"), ("sample.png", "PNG"), ("sample.heic", "HEIF"), ("sample.avif", "AVIF")]:
        image.save(folder / name, format=fmt, exif=exif, icc_profile=icc)
    image.save(folder / "sample.tif", format="TIFF", tiffinfo=exif, icc_profile=icc, compression="tiff_lzw")
    (folder / "사진.jpg").write_bytes((folder / "sample.jpg").read_bytes())
    alpha = Image.new("RGBA", (80, 40), (30, 60, 90, 0))
    alpha.putpixel((0, 0), (100, 150, 200, 255))
    alpha.save(folder / "alpha.png", exif=exif, icc_profile=icc)
    alpha.save(folder / "alpha.webp", lossless=True, exact=True, exif=exif, icc_profile=icc)
    image.save(folder / "wrong.jpg", format="GIF")
    (folder / "broken.jpg").write_bytes(b"not a photograph")
    Image.new("RGB", (9504, 6336), "#567d9a").save(folder / "sixty-mp.jpg", exif=exif)
    Image.new("RGB", (14204, 10652), "#567d9a").save(folder / "150-mp.jpg", exif=exif)


def validate(folder: Path, filename: str = "results.json") -> None:
    cases = json.loads((folder / filename).read_text())
    for case in cases:
        if case.get("error"):
            continue
        options = {"mode": "webp", "keep_exif": True, "keep_icc": True, **case.get("options", {})}
        result = process_image((folder / case["source"]).read_bytes(), options)
        with Image.open(folder / case["output"]) as image:
            assert image.size == (result.width, result.height), case
            assert image.format == {"jpg": "JPEG", "png": "PNG", "webp": "WEBP"}[result.extension], case
            assert image.getexif().get(272) == "ILCE-7CM2", case
            with Image.open(io.BytesIO(result.data)) as expected:
                assert image.info.get("icc_profile") == expected.info.get("icc_profile"), case
            if options.get("exact"):
                assert image.getpixel((1, 0)) == (30, 60, 90, 0), case
    print(f"브라우저 출력 {len(cases)}건의 형식·해상도·메타데이터 검증 통과")


if __name__ == "__main__":
    target = Path(sys.argv[1])
    if len(sys.argv) > 2 and sys.argv[2] == "--validate":
        validate(target, "large-results.json" if "--large" in sys.argv else "results.json")
    else:
        fixtures(target)
