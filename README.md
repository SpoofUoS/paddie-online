# Paddie 브라우저 버전

사진의 EXIF를 읽고 프레임을 합성하거나 WebP로 변환하는 앱이다. 이미지 처리는 브라우저의 WebAssembly Worker에서 수행한다. Python 서버나 Cloudflare 터널 없이 GitHub Pages에 배포할 수 있다. 사진 바이트는 서버로 보내지 않는다.

기존 `web/processor.py`와 `web/media.py`를 Pyodide에서 실행하므로 프레임 레이아웃, 장비명 매칭, 제조사 로고, WebP 용량 탐색을 서버 버전과 공유한다. 화면은 `web/static/`을 공유하고 입출력 경계인 `api.js`만 빌드할 때 교체한다.

## 지원 기능

- JPG, PNG, TIFF, WebP, HEIC/HEIF/HIF, AVIF 입력과 WebP·JPG·PNG 출력.
- 하단·전체 여백, 정사각형, 4:5, 사진 위 표시 프레임과 한국어 캡션.
- EXIF·ICC 유지, 원본 해상도·장축 리사이즈, WebP 무손실·투명 픽셀 옵션.
- 파일당 50MiB, 한 번에 20장, 개별 저장·ZIP 다운로드와 작업 중지.

AVIF는 브라우저 디코더를 사용한다. AVIF를 지원하는 최신 브라우저가 필요하며, 투명 AVIF의 숨은 RGB 값은 브라우저 디코딩 과정에서 사라질 수 있어 해당 입력에 `투명 영역 색상 보존`을 켜면 오류로 안내한다. 다른 입력은 Pillow에서 직접 디코딩한다.

초기 실행 파일과 글꼴은 약 19MB이며 모두 같은 Pages 주소에서 내려받는다. Chrome에서는 초기 준비가 끝난 열린 탭의 오프라인 변환을 확인했다. Safari 계열은 온라인 상태에서 검증했으며, WebKit 시험 환경의 오프라인 Blob 읽기는 실패했다. 페이지를 닫은 뒤 오프라인으로 다시 여는 기능은 제공하지 않는다.

입력 픽셀 검사 상한은 기존과 같은 1억 5,200만이다. 처리 성공 범위는 브라우저와 기기의 메모리에 영향을 받는다. 메모리가 부족하면 오류를 표시하며, 사진 크기를 자동으로 낮추지 않는다. 작업을 중지하면 Worker를 종료해 그 메모리를 해제한다.

## 빌드와 실행

빌드에는 Python과 글꼴 생성용 fontTools가 필요하다. 사진 처리 자체는 빌드 머신에서 실행하지 않는다.

```bash
python -m pip install -r web/browser/build-requirements.txt
python web/scripts/build_pages.py
python -m http.server 18880 --bind 127.0.0.1 --directory dist
```

로컬 주소는 `http://127.0.0.1:18880/pages/`이다. `dist/pages/` 전체가 배포 산출물이다. GitHub 프로젝트의 하위 경로에서도 동작하도록 모든 자산 경로를 상대 주소로 만든다.

`runtime-lock.json`은 Pyodide 버전과 런타임·글꼴의 URL 및 SHA-256을 고정한다. 빌드는 내려받은 파일의 해시를 검사하고 `.cache/pages-runtime/`에 캐시한다. 브라우저가 다른 CDN에 접속하지 않도록 런타임과 의존성 wheel을 배포물에 함께 넣는다.

한글과 `ℤ`를 함께 표시하기 위해 Google Fonts의 Noto Sans KR·Noto Sans에서 Paddie Sans Bold를 생성한다. 원본 OFL과 Pyodide 고지는 배포물의 `licenses/`에 보존한다. Barlow, 아이콘과 로고의 고지는 기존 자산과 함께 유지한다.

## 검증

Python 서버와 공유 처리기의 기존 검사는 다음과 같이 실행한다.

```bash
python -m pip install -r web/requirements.txt
python -m unittest web.tests.test_web
```

브라우저 검사는 정적 서버를 실행한 상태에서 별도 터미널에서 수행한다.

```bash
npm install --prefix web/tests
PLAYWRIGHT_SKIP_BROWSER_GC=1 npx --prefix web/tests playwright install chromium
python web/tests/make_browser_fixtures.py .cache/pages-browser-results
npm test --prefix web/tests
python web/tests/make_browser_fixtures.py .cache/pages-browser-results --validate
```

검사는 실제 파일 선택·변환·저장, 출력 크기와 메타데이터, 모바일 화면, ZIP, 취소·실패 후 재시도와 사진 전송 요청이 없는지를 확인한다. `PADDIE_TEST_URL`, `PADDIE_TEST_FIXTURES`, `PADDIE_TEST_ENGINE=webkit`으로 시험 대상을 바꿀 수 있다.

## GitHub Pages

배포 저장소는 <https://github.com/SpoofUoS/paddie-online>이다. `.github/workflows/pages.yml`은 `main`의 관련 소스가 바뀌거나 수동 실행되면 정적 산출물을 빌드해 Pages로 배포한다. Pages 설정의 배포 원본은 GitHub Actions다.

배포 소스에는 브라우저 실행에 필요한 코드·자산·데이터와 검사만 포함한다. 로컬 `.env`, 서버 자격 증명, 원본 사진과 캐시를 게시하지 않는다.

기반 프로젝트: <https://github.com/C4NU/Paddie>. 런타임: <https://pyodide.org/>. 폰트: <https://github.com/google/fonts>.
