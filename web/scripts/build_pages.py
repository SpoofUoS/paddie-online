"""Python 서버 없이 배포할 GitHub Pages 정적 산출물을 만든다."""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import shutil
import urllib.request
import zipfile
from pathlib import Path

from build_browser_font import build_font

ROOT = Path(__file__).resolve().parents[2]
BROWSER = ROOT / "web/browser"
STATIC = ROOT / "web/static"


def fetch_verified(url: str, path: Path, digest: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == digest:
        return path
    request = urllib.request.Request(url, headers={"User-Agent": "PaddiePagesBuild/1"})
    with urllib.request.urlopen(request, timeout=60) as response:
        content = response.read()
    if hashlib.sha256(content).hexdigest() != digest:
        raise ValueError(f"다운로드 검증 실패: {path.name}")
    temporary = path.with_suffix(path.suffix + ".download")
    temporary.write_bytes(content)
    temporary.replace(path)
    return path


def package_names(lock: dict, names: list[str]) -> set[str]:
    result = set(names)
    pending = list(names)
    while pending:
        for name in lock["packages"][pending.pop()]["depends"]:
            if name not in result:
                result.add(name)
                pending.append(name)
    return result


def runtime_files(config: dict, cache: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    core = config["core"]
    lock_path = fetch_verified(config["base_url"] + "pyodide-lock.json", cache / "pyodide-lock.json", core["pyodide-lock.json"])
    lock = json.loads(lock_path.read_text())
    wheels = {lock["packages"][name]["file_name"]: lock["packages"][name]["sha256"] for name in package_names(lock, config["packages"])}
    files = {**core, **wheels}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(fetch_verified, config["base_url"] + name, cache / name, digest): name for name, digest in files.items()}
        for future in concurrent.futures.as_completed(futures):
            shutil.copyfile(future.result(), destination / futures[future])


def processor_archive(output: Path, fonts: list[tuple[Path, str]]) -> None:
    names = ["web/__init__.py", "web/processor.py", "web/media.py", "resources/data/model_map.csv"]
    names += [str(path.relative_to(ROOT)) for path in (ROOT / "web/assets").rglob("*") if path.is_file()]
    names += [f"resources/fonts/barlow/barlow-{weight}.ttf" for weight in ("medium", "semibold", "bold")]
    names.append("resources/fonts/barlow/ofl.txt")
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(names):
            archive.write(ROOT / name, name)
        archive.write(BROWSER / "runtime.py", "web/browser_runtime.py")
        for path, name in fonts:
            archive.write(path, "resources/fonts/browser/" + name)


def page_html() -> str:
    text = (STATIC / "index.html").read_text()
    text = text.replace('href="/', 'href="./').replace('src="/', 'src="./')
    text = text.replace("사진은 연결된 서버에서 처리됩니다. 서버에 파일을 저장하지 않습니다.", "사진은 이 기기의 브라우저에서 처리됩니다. 사진을 서버로 보내지 않습니다.")
    text = text.replace(" 웹 앱 실행 중", ' <span id="runtime-status" role="status" aria-live="polite">사진 처리 도구 준비 중</span><button type="button" id="runtime-retry" class="text-button hidden">다시 준비</button>')
    text = text.replace('<div class="workspace-grid">', '<p class="field-help">처음 사용할 때 처리 도구와 글꼴을 내려받습니다. 큰 사진은 기기 메모리에 따라 처리하지 못할 수 있습니다.</p><div class="workspace-grid">')
    text = text.replace('<div class="action-buttons">', '<div class="action-buttons"><button type="button" id="cancel-button" class="secondary-button hidden">작업 중지</button>')
    policy = "default-src 'self'; script-src 'self' 'unsafe-eval' 'wasm-unsafe-eval'; worker-src 'self'; connect-src 'self'; img-src 'self' blob: data:; font-src 'self'; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'self'; form-action 'none'"
    return text.replace('<meta charset="utf-8" />', '<meta charset="utf-8" /><meta http-equiv="Content-Security-Policy" content="' + policy + '" />')


def build(output: Path, cache: Path) -> None:
    config = json.loads((BROWSER / "runtime-lock.json").read_text())
    if not config["fonts"]:
        raise ValueError("브라우저용 한글 글꼴 설정이 없습니다.")
    output.mkdir(parents=True, exist_ok=True)
    runtime_files(config, cache, output / "runtime")
    for item in config["fonts"]:
        fetch_verified(item["url"], cache / item["file_name"], item["sha256"])
    fonts = [(build_font(cache), "PaddieSans.ttf")]
    fonts += [(cache / item["file_name"], item["file_name"]) for item in config["fonts"] if item["file_name"].endswith(".txt")]
    processor_archive(output / "processor.zip", fonts)
    (output / "licenses").mkdir(exist_ok=True)
    for item in config["notices"]:
        source = fetch_verified(item["url"], cache / item["file_name"], item["sha256"])
        shutil.copyfile(source, output / "licenses" / item["file_name"])
    for source, name in fonts:
        if name.endswith(".txt"):
            shutil.copyfile(source, output / "licenses" / name)
    shutil.copyfile(ROOT / "resources/fonts/barlow/ofl.txt", output / "licenses/Barlow-OFL.txt")
    shutil.copytree(ROOT / "web/assets", output / "assets", dirs_exist_ok=True)
    shutil.copyfile(ROOT / "resources/barlow-light.ttf", output / "assets/barlow-light.ttf")
    for name in ("app.js", "app.css", "media.css", "responsive.css"):
        text = (STATIC / name).read_text().replace('url("/', 'url("./')
        (output / name).write_text(text)
    for name in ("api.js", "worker.js"):
        shutil.copyfile(BROWSER / name, output / name)
    (output / "index.html").write_text(page_html())
    (output / ".nojekyll").touch()
    (output / "build.json").write_text(json.dumps({"runtime": config["version"], "processing": "browser-only"}) + "\n")
    size = sum(path.stat().st_size for path in output.rglob("*") if path.is_file())
    print(f"GitHub Pages 산출물: {output} ({size:,}바이트)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist/pages")
    parser.add_argument("--runtime-cache", type=Path, default=ROOT / ".cache/pages-runtime")
    args = parser.parse_args()
    build(args.output.resolve(), args.runtime_cache.resolve())


if __name__ == "__main__":
    main()
