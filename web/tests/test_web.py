import base64
import io
import json
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

from PIL import Image, ImageCms

from web.media import MediaError, equipment_catalog, get_equipment_image, public_logos
from web.processor import (
    MAX_IMAGE_BYTES, MAX_PIXELS, WEBP_QUALITY_STEPS, ProcessingError, _draw_metrics,
    _font, _icon_mask, _identity_groups, _metric_geometry, _metric_values, _webp_under_limit,
    inspect_image, process_image,
)
from web.server import Handler


def sample_image(orientation=1, model="ILCE-7RM3", lens="", make="SONY", lens_make=""):
    image = Image.new("RGB", (80, 40), "#a35336")
    exif = Image.Exif()
    exif[274] = orientation
    exif[272] = model
    exif[271] = make
    exif[34855] = 100
    if lens:
        exif[42036] = lens
    if lens_make:
        exif[42035] = lens_make
    output = io.BytesIO()
    image.save(output, format="JPEG", exif=exif)
    return output.getvalue()


def sample_heif():
    image = Image.new("RGB", (80, 40), "#a35336")
    exif = Image.Exif()
    exif[271] = "SONY"
    exif[272] = "ILCE-7CM2"
    output = io.BytesIO()
    image.save(output, format="HEIF", quality=80, exif=exif)
    return output.getvalue()


def sample_avif():
    image = Image.new("RGB", (80, 40), "#a35336")
    exif = Image.Exif()
    exif[271] = "SONY"
    exif[272] = "ILCE-7CM2"
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    output = io.BytesIO()
    image.save(output, format="AVIF", quality=80, exif=exif, icc_profile=icc)
    return output.getvalue()


class ProcessorTests(unittest.TestCase):
    def test_tiff_exif_survives_decoding_and_orientation(self):
        exif = Image.Exif()
        exif.update({271: "SONY", 272: "ILCE-7CM2", 274: 6})
        source = io.BytesIO()
        Image.new("RGB", (80, 40), "red").save(source, format="TIFF", tiffinfo=exif, compression="tiff_lzw")
        result = process_image(source.getvalue(), {"mode": "webp", "keep_exif": True})
        with Image.open(io.BytesIO(result.data)) as image:
            self.assertEqual(image.size, (40, 80))
            self.assertEqual(image.getexif()[272], "ILCE-7CM2")
            self.assertIn(image.getexif().get(274), (None, 1))

    def test_inspection_and_frame_to_webp(self):
        details = inspect_image(sample_image())
        self.assertEqual(details["body_raw"], "ILCE-7RM3")
        self.assertEqual(details["logo"], "sony")
        result = process_image(sample_image(), {"mode": "frame", "frame_layout": "square"})
        with Image.open(io.BytesIO(result.data)) as image:
            self.assertEqual(image.format, "WEBP")
            self.assertEqual(image.size, (1440, 1440))
        self.assertNotIn("ISO", result.caption)

    def test_heif_input_inspection_and_conversion(self):
        raw = sample_heif()
        self.assertEqual(inspect_image(raw)["body"], "α7C II")
        converted = process_image(raw, {"mode": "webp", "size_limit_mb": 1})
        framed = process_image(raw, {"mode": "frame", "size_limit_mb": 1})
        with Image.open(io.BytesIO(converted.data)) as image:
            self.assertEqual(image.format, "WEBP")
            self.assertEqual(image.size, (80, 40))
        self.assertIn("α7C II", framed.caption)
        self.assertLessEqual(len(framed.data), 1_000_000)

    def test_avif_input_preserves_exif_and_icc_when_selected(self):
        raw = sample_avif()
        self.assertEqual(inspect_image(raw)["body"], "α7C II")
        converted = process_image(raw, {
            "mode": "webp", "size_limit_mb": 1, "keep_exif": True, "keep_icc": True,
        })
        framed = process_image(raw, {"mode": "frame", "size_limit_mb": 1})
        with Image.open(io.BytesIO(converted.data)) as image:
            self.assertEqual(image.format, "WEBP")
            self.assertEqual(image.size, (80, 40))
            self.assertEqual(image.getexif().get(272), "ILCE-7CM2")
            self.assertTrue(image.info.get("icc_profile"))
        self.assertIn("α7C II", framed.caption)
        self.assertLessEqual(len(framed.data), 1_000_000)

    def test_local_equipment_matches_exif_without_network(self):
        raw = sample_image(model="ILCE-7CM2", lens="FE 24mm F1.4 GM")
        details = inspect_image(raw)
        self.assertEqual(details["body"], "α7C II")
        self.assertEqual(details["lens"], "FE 24mm F1.4 GM")
        self.assertIsNone(details["camera_asset"])
        self.assertIsNone(details["lens_asset"])
        with patch("web.processor.get_commons_image", side_effect=AssertionError("인터넷 요청")):
            with_equipment = process_image(raw, {"mode": "frame", "frame_layout": "square", "format": "png"})
        without_equipment = process_image(raw, {
            "mode": "frame", "frame_layout": "square", "format": "png",
            "equipment_camera": "none", "equipment_lens": "none",
        })
        self.assertTrue(with_equipment.data == without_equipment.data)
        with self.assertRaises(MediaError):
            get_equipment_image("sony-fe24gm", "lens")

    def test_lens_model_matches_when_camera_make_differs(self):
        details = inspect_image(sample_image(model="ILCE-7CM2", lens="35mm F1.4 DG DN | Art"))
        self.assertEqual(details["lens"], "35mm F1.4 DG DN Art")
        self.assertIsNone(details["lens_asset"])

    def test_logo_changes_frame_and_equipment_photo_is_disabled(self):
        options = {"mode": "frame", "frame_layout": "square", "format": "png"}
        plain = process_image(sample_image(), {**options, "logo": "none"})
        branded = process_image(sample_image(), {**options, "logo": "auto"})
        self.assertNotEqual(plain.data, branded.data)
        with patch("web.processor.get_commons_image", side_effect=AssertionError("사진을 가져오면 안 됨")):
            equipped = process_image(sample_image(), {**options, "media_camera": "File:Test.png"})
        self.assertTrue(equipped.data == branded.data)

    def test_metric_style_changes_caption_and_image(self):
        options = {"mode": "frame", "frame_layout": "square", "format": "png"}
        icons = process_image(sample_image(), {**options, "metrics_style": "icons"})
        text = process_image(sample_image(), {**options, "metrics_style": "text"})
        self.assertNotIn("ISO", icons.caption)
        self.assertIn("ISO 100", text.caption)
        self.assertNotEqual(icons.data, text.data)
        self.assertEqual(_metric_values({34855: 100})[-1], ("iso", "100"))
        self.assertEqual(_font(28, "Sony").getname()[1], "Bold")

    def test_metric_icon_and_value_share_visible_center(self):
        for key, value in (("focal", "24mm"), ("aper", "F/5.6"), ("ss", "1/800s"), ("iso", "100")):
            with self.subTest(key=key):
                canvas = Image.new("RGB", (1600, 80), "white")
                size, _, _, total = _metric_geometry(canvas, [(key, value)])
                left = round(canvas.width - total)
                _draw_metrics(canvas, [(key, value)], (0, 0, canvas.width, canvas.height), "black")
                icon = canvas.crop((left, 0, left + size, canvas.height)).convert("L")
                label = canvas.crop((left + size, 0, canvas.width, canvas.height)).convert("L")
                icon_box = icon.point(lambda pixel: 255 if pixel < 128 else 0).getbbox()
                label_box = label.point(lambda pixel: 255 if pixel < 128 else 0).getbbox()
                self.assertIsNotNone(icon_box)
                self.assertIsNotNone(label_box)
                self.assertLessEqual(abs((icon_box[1] + icon_box[3]) - (label_box[1] + label_box[3])), 2)

    def test_camera_and_lens_icons_are_distinct_and_centered_when_small(self):
        for size in (16, 30):
            camera = _icon_mask("camera", size)
            lens = _icon_mask("lens", size)
            self.assertNotEqual(camera.tobytes(), lens.tobytes())
            for icon in (camera, lens):
                left, top, right, bottom = icon.getbbox()
                self.assertLessEqual(abs((left + right) / 2 - size / 2), 1)
                self.assertLessEqual(abs((top + bottom) / 2 - size / 2), 1)

    def test_webp_orients_resizes_and_keeps_normalized_exif(self):
        result = process_image(sample_image(6), {
            "mode": "webp", "resize": True, "resize_axis": "long",
            "resize_size": 160, "keep_exif": True,
        })
        with Image.open(io.BytesIO(result.data)) as image:
            self.assertEqual(image.format, "WEBP")
            self.assertEqual(image.size, (80, 160))
            self.assertNotEqual(image.getexif().get(274), 6)

    def test_webp_limit_and_long_edge_resolution(self):
        source = io.BytesIO()
        Image.effect_noise((1600, 1200), 100).convert("RGB").save(source, format="PNG")
        original = process_image(source.getvalue(), {"mode": "webp", "size_limit_mb": 2})
        self.assertLessEqual(len(original.data), 2_000_000)
        self.assertEqual((original.width, original.height), (1600, 1200))
        resized = process_image(source.getvalue(), {
            "mode": "webp", "size_limit_mb": 1, "resize": True,
            "resize_axis": "long", "resize_size": 800,
        })
        self.assertLessEqual(len(resized.data), 1_000_000)
        self.assertEqual((resized.width, resized.height), (800, 600))
        framed = process_image(source.getvalue(), {"mode": "frame", "size_limit_mb": 1})
        self.assertLessEqual(len(framed.data), 1_000_000)
        self.assertEqual(framed.extension, "webp")

    def test_sony_61_megapixel_original_resolution(self):
        width, height = 9504, 6336
        self.assertLessEqual(width * height, MAX_PIXELS)
        source = io.BytesIO()
        Image.new("RGB", (width, height), "#567d9a").save(source, format="JPEG")
        result = process_image(source.getvalue(), {"mode": "webp", "size_limit_mb": 30})
        self.assertEqual((result.width, result.height), (width, height))
        self.assertLessEqual(len(result.data), 30_000_000)
        with Image.open(io.BytesIO(result.data)) as image:
            self.assertEqual(image.size, (width, height))

    def test_medium_format_150mp_dimensions_fit_pixel_limit(self):
        self.assertEqual(MAX_PIXELS, 152_000_000)
        self.assertLessEqual(14204 * 10652, MAX_PIXELS)

    def test_input_over_old_25_mib_limit_is_accepted(self):
        raw = sample_image() + b"\0" * (25 * 1024 * 1024)
        self.assertLess(len(raw), MAX_IMAGE_BYTES)
        result = process_image(raw, {"mode": "webp", "size_limit_mb": 1})
        self.assertEqual((result.width, result.height), (80, 40))

    def test_webp_uses_requested_quality_steps_and_first_fitting_result(self):
        image = Image.new("RGB", (8, 8), "red")
        calls = []

        def encode(_image, _format, options):
            calls.append(options["quality"])
            return b"x" * (900 if options["quality"] <= 77.5 else 1100)

        with patch("web.processor._encode_image", side_effect=encode):
            result = _webp_under_limit(image, {"lossless": False, "method": 2}, 1000)
        self.assertEqual(calls, [100, 90, 85, 80, 77.5])
        self.assertEqual(len(result), 900)

        calls.clear()
        with patch("web.processor._encode_image", side_effect=encode):
            with self.assertRaisesRegex(ProcessingError, "품질 50"):
                _webp_under_limit(image, {"lossless": False, "method": 2}, 800)
        self.assertEqual(tuple(calls), WEBP_QUALITY_STEPS)

    def test_webp_limit_rejects_invalid_or_unreachable_size(self):
        for size in (0, 4, 25, 51, "5", True):
            with self.subTest(size=size), self.assertRaises(ProcessingError):
                process_image(sample_image(), {"size_limit_mb": size})
        self.assertLess(MAX_IMAGE_BYTES, 51 * 1024 * 1024)
        self.assertLessEqual(len(process_image(sample_image(), {"size_limit_mb": 30}).data), 30_000_000)
        source = io.BytesIO()
        Image.new("RGB", (80, 40), "red").save(source, format="JPEG", icc_profile=b"x" * 1_100_000)
        with self.assertRaisesRegex(ProcessingError, "용량 제한"):
            process_image(source.getvalue(), {"mode": "webp", "size_limit_mb": 1, "keep_icc": True})
        with self.assertRaisesRegex(ProcessingError, "무손실 WebP"):
            process_image(source.getvalue(), {
                "mode": "webp", "size_limit_mb": 1, "keep_icc": True, "lossless": True,
            })
        without_icc = process_image(source.getvalue(), {"mode": "webp", "size_limit_mb": 1})
        self.assertLessEqual(len(without_icc.data), 1_000_000)

    def test_frame_uses_exif_and_original_ratio(self):
        result = process_image(sample_image(), {
            "mode": "frame", "frame_layout": "four-five", "format": "png", "metrics_style": "text",
        })
        with Image.open(io.BytesIO(result.data)) as image:
            self.assertEqual(image.format, "PNG")
            self.assertEqual(image.size, (1080, 1350))
        self.assertIn("α7RM3", result.caption)
        self.assertIn("ISO 100", result.caption)

    def test_invalid_image_and_options_are_rejected(self):
        with self.assertRaises(ProcessingError):
            process_image(b"not an image", {})
        with self.assertRaises(ProcessingError):
            process_image(sample_heif()[:100], {})
        with self.assertRaises(ProcessingError):
            process_image(sample_image(), {"quality": 101})
        with self.assertRaises(ProcessingError):
            process_image(sample_image(), {"logo": "../../other"})
        with self.assertRaises(ProcessingError):
            process_image(sample_image(), {"name_style": "unknown"})
        with self.assertRaises(ProcessingError):
            process_image(sample_image(), {"camera_alias": "x\ninvalid", "name_style": "nickname"})

    def test_name_styles_and_distinct_maker_logos(self):
        raw = sample_image(model="NIKON Z f", lens="35mm F1.4 DG DN | Art", make="NIKON CORPORATION", lens_make="SIGMA")
        official = process_image(raw, {"name_style": "official"})
        nickname = process_image(raw, {"name_style": "nickname"})
        custom = process_image(raw, {"name_style": "nickname", "camera_alias": "내 카메라", "lens_alias": "내 렌즈"})
        self.assertIn("Z f", official.caption)
        self.assertIn("ℤ f", nickname.caption)
        self.assertIn("내 카메라 · 내 렌즈", custom.caption)
        exif = {271: "NIKON CORPORATION", 272: "NIKON Z f", 42035: "SIGMA", 42036: "35mm F1.4 DG DN | Art"}
        self.assertEqual([group[1] for group in _identity_groups({}, exif)], ["nikon", "sigma"])
        same = {271: "SONY", 272: "ILCE-7CM2", 42036: "FE 24mm F1.4 GM"}
        self.assertEqual([group[1] for group in _identity_groups({}, same)], ["sony", None])
        lens_only = {271: "SONY", 42036: "FE 24mm F1.4 GM"}
        self.assertEqual([group[0] for group in _identity_groups({}, lens_only)], ["lens"])

    def test_no_exif_photo_keeps_frame(self):
        photo = io.BytesIO()
        Image.new("RGB", (500, 300), "#506a70").save(photo, "JPEG")
        result = process_image(photo.getvalue(), {})
        self.assertEqual(result.caption, "촬영 정보 없음")
        with Image.open(io.BytesIO(result.data)) as image:
            self.assertEqual(image.format, "WEBP")
        custom = process_image(photo.getvalue(), {"name_style": "nickname", "camera_alias": "내 카메라"})
        self.assertEqual(custom.caption, "내 카메라")

    def test_long_alias_stays_inside_frame(self):
        raw = sample_image(model="ILCE-7CM2", lens="FE 24mm F1.4 GM")
        result = process_image(raw, {
            "frame_layout": "square", "format": "png", "name_style": "nickname",
            "camera_alias": "A" * 80, "lens_alias": "B" * 80,
        })
        with Image.open(io.BytesIO(result.data)) as image:
            footer = image.crop((0, 1300, image.width, image.height)).convert("L")
            ink = footer.point(lambda pixel: 255 if pixel < 100 else 0).getbbox()
        self.assertIsNotNone(ink)
        self.assertGreaterEqual(ink[0], 60)
        self.assertLessEqual(ink[2], 1380)


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def test_page_and_conversion_endpoint(self):
        with urlopen(self.base + "/") as response:
            self.assertIn(b"Paddie", response.read())
        with urlopen(self.base + "/responsive.css") as response:
            self.assertIn(b"max-width: 600px", response.read())
        body = json.dumps({"image": base64.b64encode(sample_image()).decode("ascii"), "options": {"mode": "webp"}}).encode()
        request = Request(self.base + "/api/process", body, {"Content-Type": "application/json"}, method="POST")
        with urlopen(request) as response:
            self.assertEqual(response.headers["Content-Type"], "image/webp")
            with Image.open(io.BytesIO(response.read())) as image:
                self.assertEqual(image.size, (80, 40))
        heif_body = json.dumps({"image": base64.b64encode(sample_heif()).decode("ascii")}).encode()
        heif_request = Request(self.base + "/api/process", heif_body, {"Content-Type": "application/json"}, method="POST")
        with urlopen(heif_request) as response:
            self.assertEqual(response.headers["Content-Type"], "image/webp")
            self.assertLessEqual(len(response.read()), 5_000_000)
        avif_body = json.dumps({"image": base64.b64encode(sample_avif()).decode("ascii")}).encode()
        avif_request = Request(self.base + "/api/process", avif_body, {"Content-Type": "application/json"}, method="POST")
        with urlopen(avif_request) as response:
            self.assertEqual(response.headers["Content-Type"], "image/webp")
            self.assertLessEqual(len(response.read()), 5_000_000)

    def test_brand_and_inspection_endpoints(self):
        with urlopen(self.base + "/api/brands") as response:
            brands = json.load(response)
            self.assertEqual(len(brands), len(public_logos()))
            self.assertGreaterEqual(len(brands), 25)
        with urlopen(self.base + "/assets/logos/sony.png") as response:
            with Image.open(io.BytesIO(response.read())) as image:
                self.assertEqual(image.format, "PNG")
        with urlopen(self.base + "/api/equipment") as response:
            equipment = json.load(response)
            self.assertEqual(equipment, [])
            self.assertEqual(len(equipment_catalog()), 15)
        with self.assertRaises(HTTPError) as missing:
            urlopen(self.base + "/assets/equipment/sony-a7c2.webp")
        self.assertEqual(missing.exception.code, 404)
        body = json.dumps({"image": base64.b64encode(sample_image()).decode("ascii")}).encode()
        request = Request(self.base + "/api/inspect", body, {"Content-Type": "application/json"}, method="POST")
        with urlopen(request) as response:
            self.assertEqual(json.load(response)["logo"], "sony")

    def test_search_endpoint_returns_license_filtered_media(self):
        asset = {"title": "File:Example.jpg", "license": "CC0", "source": "https://commons.wikimedia.org/wiki/File:Example.jpg"}
        with patch("web.server.search_media", return_value=[asset]) as search:
            with urlopen(self.base + "/api/media/search?query=Sony%20camera") as response:
                self.assertEqual(json.load(response), [asset])
            search.assert_called_once_with("Sony camera")

    def test_image_requests_do_not_process_concurrently(self):
        body = json.dumps({"image": base64.b64encode(sample_image()).decode("ascii"), "options": {"mode": "webp"}}).encode()
        gate = threading.Barrier(3)
        counter_lock = threading.Lock()
        active = 0
        peak = 0
        responses = []

        def tracked_process(raw, options):
            nonlocal active, peak
            with counter_lock:
                active += 1
                peak = max(peak, active)
            try:
                time.sleep(0.1)
                return process_image(raw, options)
            finally:
                with counter_lock:
                    active -= 1

        def request_image():
            gate.wait()
            request = Request(self.base + "/api/process", body, {"Content-Type": "application/json"}, method="POST")
            with urlopen(request) as response:
                responses.append(response.status)

        with patch("web.server.process_image", side_effect=tracked_process):
            workers = [threading.Thread(target=request_image) for _ in range(2)]
            for worker in workers:
                worker.start()
            gate.wait()
            for worker in workers:
                worker.join(timeout=5)
        self.assertEqual(responses, [200, 200])
        self.assertEqual(peak, 1)

    def test_endpoint_rejects_invalid_input(self):
        request = Request(self.base + "/api/process", b'{}', {"Content-Type": "application/json"}, method="POST")
        with self.assertRaises(HTTPError) as caught:
            urlopen(request)
        self.assertEqual(caught.exception.code, 400)


if __name__ == "__main__":
    unittest.main()
