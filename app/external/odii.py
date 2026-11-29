"""한국관광공사 관광지 오디오 가이드정보 (오디, 공공데이터포털) = 해설 대본·음원 (API 16).

https://apis.data.go.kr/B551011/Odii/storySearchList
- keyword: 장소 이름, langCode: ko / en
- 결과: title(이야기 제목), script(대본), audioUrl(음원), playTime(재생 초), imageUrl
공통 파라미터는 TourAPI와 같다 (serviceKey, MobileOS, MobileApp, _type=json). 키도 같은 공공데이터포털 키.

한 장소에 이야기가 여러 개일 수 있다. 제목에 장소 이름이 들어간 이야기 중 음원이 있는 것을 먼저 쓴다.
검색어를 바꾸고 싶으면 places.json의 "odii": {"ko": ..., "en": ...}에 적는다 (오디에 다른 이름으로 올라간 장소. 영어는 이름이 다른 경우가 많음).
"""

from dataclasses import dataclass

import httpx

from app.external.base import TTLCache, clean_text, get_json, normalize_key, same_name
from app.external.tour import APP_NAME, data_go_items

URL = "https://apis.data.go.kr/B551011/Odii/storySearchList"


@dataclass(frozen=True)
class OdiiStory:
    title: str
    script: str
    audio_url: str | None
    duration_seconds: int | None


class OdiiApi:
    def __init__(self, key: str, http: httpx.Client | None = None) -> None:
        self.key = normalize_key(key) if key else ""
        self.http = http or httpx.Client()
        self._cache = TTLCache(ttl_seconds=24 * 60 * 60, failure_ttl_seconds=10 * 60)

    @property
    def enabled(self) -> bool:
        return bool(self.key)

    def story(self, keyword: str, lang: str = "ko") -> OdiiStory | None:
        if not self.enabled or not keyword:
            return None
        return self._cache.get_or_load((lang, keyword), lambda: self._load(keyword, lang))

    def _load(self, keyword: str, lang: str) -> OdiiStory | None:
        query = {
            "serviceKey": self.key,
            "MobileOS": "ETC",
            "MobileApp": APP_NAME,
            "_type": "json",
            "langCode": lang if lang in ("ko", "en") else "ko",
            "keyword": keyword,
            "numOfRows": 20,
            "pageNo": 1,
        }
        items = data_go_items(get_json(self.http, URL, query, name="오디 이야기 검색"))
        with_script = [i for i in items if clean_text(i.get("script"))]
        if not with_script:
            return None
        # 제목이 장소와 맞는 것 > 음원이 있는 것 순으로 고른다 (같은 장소 이야기가 여러 개면 음원 있는 쪽)
        best = min(with_script, key=lambda i: (not same_name(keyword, i.get("title", "")), not i.get("audioUrl")))
        try:
            seconds = int(best.get("playTime")) if best.get("playTime") else None
        except (TypeError, ValueError):
            seconds = None
        return OdiiStory(
            title=best.get("title") or keyword,
            script=clean_text(best.get("script")),
            audio_url=best.get("audioUrl") or None,
            duration_seconds=seconds,
        )
