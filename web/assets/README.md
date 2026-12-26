# 프레임 자산

`logos.json`에 26개 제조사 로고의 Wikimedia Commons 파일 제목과 자동 인식 별칭을 기록했다. PNG 파일은 `python -m web.scripts.fetch_logos`로 해당 파일 페이지의 퍼블릭 도메인 상태를 확인한 뒤 썸네일로 받는다.

각 로고의 출처는 `https://commons.wikimedia.org/wiki/` 뒤에 `logos.json`의 `title`에서 공백을 `_`로 바꿔 확인할 수 있다. 로고는 상표일 수 있으므로 사진의 장비를 식별하는 용도로 표시한다.

`equipment.json`은 카메라 10종·렌즈 5종의 제조사 명칭과 모델명 별칭을 기록한다. 원래 사용한 Wikimedia Commons 파일 제목·저작자·라이선스도 재활성화 검토용으로 남겼다. 제품 사진 WebP 15개는 저장소에서 제거했다. 모델명 매칭은 사진 파일 없이도 공식 명칭 표시에 사용한다. `python -m web.scripts.fetch_equipment`는 다시 사진을 받는 수동 명령이며 현재 실행할 필요가 없다.

Commons 검색과 사진 합성 코드는 다시 활성화할 때 사용할 수 있도록 남겼다. 현재 `/api/equipment`는 빈 목록이고 `/api/inspect`는 없는 사진의 URL을 반환하지 않는다. 사진 기능을 다시 켜면 CC BY 사진의 저작자·라이선스·출처와 변경 사실을 함께 표시해야 한다. 배경을 제거해도 원본 사진의 이용 조건은 사라지지 않는다. [Creative Commons의 CC BY 조건](https://creativecommons.org/licenses/by/4.0/)을 확인한다.

`icons/`의 `camera`, `focus`, `aperture`, `clock`, `angle`, `square-rounded` PNG는 [Tabler Icons](https://github.com/tabler/tabler-icons)의 v3.41.0 아이콘이다. `focus`는 렌즈 정면, `angle`은 화각을 나타낸다. MIT 라이선스 전문은 `icons/LICENSE`에 둔다. ISO 글자는 `square-rounded` 윤곽 안에 렌더링한다.
