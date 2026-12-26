"""로컬에서 실행하는 Paddie 웹 서버."""

from __future__ import annotations

import argparse
import base64
import binascii
import json
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from web.media import MediaError, equipment_catalog, equipment_image_path, logo_path, public_equipment, public_logos, search_media
from web.processor import MAX_IMAGE_BYTES, ProcessingError, ROOT, inspect_image, process_image


STATIC = Path(__file__).resolve().parent / "static"
ASSETS = {
    "/": (STATIC / "index.html", "text/html; charset=utf-8"),
    "/app.css": (STATIC / "app.css", "text/css; charset=utf-8"),
    "/responsive.css": (STATIC / "responsive.css", "text/css; charset=utf-8"),
    "/media.css": (STATIC / "media.css", "text/css; charset=utf-8"),
    "/app.js": (STATIC / "app.js", "text/javascript; charset=utf-8"),
    "/api.js": (STATIC / "api.js", "text/javascript; charset=utf-8"),
    "/assets/barlow-light.ttf": (ROOT / "resources/barlow-light.ttf", "font/ttf"),
}
CONTENT_TYPES = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
MAX_REQUEST_BYTES = (MAX_IMAGE_BYTES * 4 // 3) + 100_000
PROCESSING_LOCK = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    def _respond(self, status: HTTPStatus, content: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(content)

    def _error(self, status: HTTPStatus, message: str) -> None:
        content = json.dumps({"error": message}, ensure_ascii=False).encode("utf-8")
        self._respond(status, content, "application/json; charset=utf-8")

    def _json(self, data: object) -> None:
        self._respond(HTTPStatus.OK, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        if url.path == "/api/health":
            self._respond(HTTPStatus.OK, b'{"status":"ok"}', "application/json; charset=utf-8")
            return
        if url.path == "/api/brands":
            self._json(public_logos())
            return
        if url.path == "/api/equipment":
            self._json([public_equipment(item) for item in equipment_catalog() if equipment_image_path(item).is_file()])
            return
        if url.path == "/api/media/search":
            try:
                query = parse_qs(url.query).get("query", [""])[0]
                self._json(search_media(query))
            except MediaError as error:
                self._error(HTTPStatus.BAD_REQUEST, str(error))
            return
        if url.path.startswith("/assets/logos/") and url.path.endswith(".png"):
            brand_id = url.path.removeprefix("/assets/logos/").removesuffix(".png")
            try:
                self._respond(HTTPStatus.OK, logo_path(brand_id).read_bytes(), "image/png")
            except (MediaError, OSError):
                self._error(HTTPStatus.NOT_FOUND, "제조사 로고를 찾을 수 없습니다.")
            return
        if url.path.startswith("/assets/equipment/") and url.path.endswith(".webp"):
            equipment_id = url.path.removeprefix("/assets/equipment/").removesuffix(".webp")
            if equipment_id not in {item["id"] for item in equipment_catalog()}:
                self._error(HTTPStatus.NOT_FOUND, "장비 사진을 찾을 수 없습니다.")
                return
            try:
                item = next(item for item in equipment_catalog() if item["id"] == equipment_id)
                path = equipment_image_path(item)
                self._respond(HTTPStatus.OK, path.read_bytes(), "image/webp")
            except OSError:
                self._error(HTTPStatus.NOT_FOUND, "장비 사진을 찾을 수 없습니다.")
            return
        asset = ASSETS.get(url.path) if not url.query else None
        if asset is None:
            self._error(HTTPStatus.NOT_FOUND, "페이지를 찾을 수 없습니다.")
            return
        path, content_type = asset
        try:
            self._respond(HTTPStatus.OK, path.read_bytes(), content_type)
        except OSError:
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "화면 파일을 읽을 수 없습니다.")

    def _payload(self) -> tuple[bytes, dict]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if not 0 < length <= MAX_REQUEST_BYTES:
            raise ProcessingError("이미지는 50MB 이하여야 합니다.")
        if self.headers.get_content_type() != "application/json":
            raise ProcessingError("JSON 요청이 필요합니다.")
        payload = json.loads(self.rfile.read(length))
        if not isinstance(payload, dict) or not isinstance(payload.get("image"), str):
            raise ProcessingError("이미지가 포함되지 않았습니다.")
        return base64.b64decode(payload["image"], validate=True), payload.get("options", {})

    def do_POST(self) -> None:
        if self.path not in {"/api/process", "/api/inspect"}:
            self._error(HTTPStatus.NOT_FOUND, "요청 경로를 찾을 수 없습니다.")
            return
        with PROCESSING_LOCK:
            self._process_request()

    def _process_request(self) -> None:
        try:
            raw, options = self._payload()
            if self.path == "/api/inspect":
                self._json(inspect_image(raw))
                return
            result = process_image(raw, options)
        except (UnicodeDecodeError, json.JSONDecodeError, binascii.Error, ProcessingError) as error:
            self._error(HTTPStatus.BAD_REQUEST, str(error) if isinstance(error, ProcessingError) else "요청을 읽을 수 없습니다.")
            return
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", CONTENT_TYPES[result.extension])
        self.send_header("Content-Length", str(len(result.data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Image-Width", str(result.width))
        self.send_header("X-Image-Height", str(result.height))
        self.send_header("X-Image-Extension", result.extension)
        self.end_headers()
        self.wfile.write(result.data)


def main() -> None:
    parser = argparse.ArgumentParser(description="Paddie 웹 앱")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Paddie 웹 앱: http://{args.host}:{server.server_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
