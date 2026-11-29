"""한국관광공사 국문·영문 관광정보 (TourAPI 4.0, 공공데이터포털) = 운영 정보 (API 13).

국문: https://apis.data.go.kr/B551011/KorService2/{기능}
영문: https://apis.data.go.kr/B551011/EngService2/{기능}
- searchKeyword2: 이름으로 찾아 contentid, contenttypeid를 얻는다
- detailIntro2:   contentId + contentTypeId로 이용 시간, 쉬는 날, 이용 요금 등
공통 파라미터: serviceKey, MobileOS=ETC, MobileApp, _type=json

장소 번호는 places.json의 "tour": {"ko": [contentid, contenttypeid], "en": [...]}에 적어 둔다 (국문·영문 번호가 다름).
비어 있으면 장소 이름으로 찾는다 (python -m app.external.check 가 찾은 번호를 보여 준다).
이름 검색은 결과가 엉뚱할 수 있어서(예: "광화문" → "고디바 광화문점") 번호를 적어 두는 것이 정확하다.

주의 (2026-11 확인): KorService2는 지역을 areaCode가 아니라 법정동 코드 lDongRegnCd(서울 11)로 거른다.
"※ 자세한 사항은 전화 문의 요망" 같은 안내 문구만 있는 칸은 값이 없는 것으로 보고 임시 데이터를 쓴다.
Q-07: 처음 한 번 가져와 저장. 지금은 DB가 없어서 하루 동안 메모리에 둔다.
"""

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from app.external.base import TTLCache, clean_text, get_json, normalize_key, same_name

BASE = "https://apis.data.go.kr/B551011"
SERVICES = {"ko": "KorService2", "en": "EngService2"}
SEOUL_REGION_CODE = 11  # 법정동 시도 코드 (lDongRegnCd)
APP_NAME = "WalkCreatorCrew"
SIGHT_TYPES = {"12", "14", "76", "78"}  # 관광지·문화시설 (국문 12·14, 영문 76·78)


@dataclass(frozen=True)
class TourOperatingInfo:
    content_id: str
    opening_hours: str | None
    closed_days: str | None
    admission_fee: str | None
    fetched_at: datetime


def data_go_items(data: Any) -> list[dict]:
    """공공데이터포털 JSON에서 item 목록을 꺼낸다. 결과가 하나면 dict, 없으면 ""로 오는 경우도 맞춘다."""
    body = ((data or {}).get("response") or {}).get("body") or {}
    items = body.get("items") or {}
    item = items.get("item") if isinstance(items, dict) else None
    if isinstance(item, dict):
        return [item]
    return item if isinstance(item, list) else []


class TourApi:
    def __init__(self, key: str, http: httpx.Client | None = None) -> None:
        self.key = normalize_key(key) if key else ""
        self.http = http or httpx.Client()
        self._cache = TTLCache(ttl_seconds=24 * 60 * 60, failure_ttl_seconds=10 * 60)

    @property
    def enabled(self) -> bool:
        return bool(self.key)

    def _call(self, lang: str, operation: str, **params) -> list[dict]:
        service = SERVICES.get(lang, SERVICES["ko"])
        query = {"serviceKey": self.key, "MobileOS": "ETC", "MobileApp": APP_NAME, "_type": "json", **params}
        return data_go_items(get_json(self.http, f"{BASE}/{service}/{operation}", query, name=f"TourAPI {operation}"))

    def find_content(self, name: str, lang: str = "ko") -> tuple[str, str] | None:
        """이름으로 서울 안의 관광정보를 찾아 (contentid, contenttypeid). 이름이 맞는 첫 결과."""
        if not self.enabled:
            return None

        def load():
            items = self._call(lang, "searchKeyword2", keyword=name, lDongRegnCd=SEOUL_REGION_CODE, numOfRows=20, pageNo=1)
            candidates = [i for i in items if i.get("contentid") and same_name(name, i.get("title", ""))]
            if not candidates:
                return None
            # 이름이 똑같은 것 > 관광지·문화시설 > 나머지 (예: "환구단"을 찾을 때 "환구단 주차장"보다 "환구단")
            candidates.sort(key=lambda i: (_norm(i["title"]) != _norm(name), str(i.get("contenttypeid")) not in SIGHT_TYPES))
            best = candidates[0]
            return str(best["contentid"]), str(best.get("contenttypeid", ""))

        return self._cache.get_or_load(("find", lang, name), load)

    def operating_info(
        self, name: str, lang: str = "ko", pinned: tuple[str, str] | None = None
    ) -> TourOperatingInfo | None:
        """pinned: places.json에 적어 둔 (contentid, contenttypeid). 없으면 이름으로 찾는다."""
        if not self.enabled:
            return None

        def load():
            found = pinned or self.find_content(name, lang)
            if not found:
                return None
            cid, type_id = found
            items = self._call(lang, "detailIntro2", contentId=cid, contentTypeId=type_id)
            if not items:
                return None
            row = items[0]
            # 관광지(12, 영문 76)는 usetime/restdate, 문화시설(14, 영문 78)은 usetimeculture/restdateculture/usefee
            info = TourOperatingInfo(
                content_id=cid,
                opening_hours=_useful(row.get("usetime") or row.get("usetimeculture")),
                closed_days=_useful(row.get("restdate") or row.get("restdateculture")),
                admission_fee=_useful(row.get("usefee")),
                fetched_at=datetime.now(UTC),
            )
            if not (info.opening_hours or info.closed_days or info.admission_fee):
                return None
            return info

        return self._cache.get_or_load(("intro", lang, name, pinned), load)


def _useful(value: str | None) -> str | None:
    """정리한 글자. "※ 자세한 사항은 전화 문의 요망"처럼 안내만 있으면 None."""
    text = clean_text(value)
    if text and text.startswith("※") and "문의" in text:
        return None
    return text


def _norm(text: str) -> str:
    return re.sub(r"[\s·()\[\]\-]", "", text).lower()
