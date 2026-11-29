"""키를 넣은 뒤 바깥 API가 잘 되는지 한 번에 확인하는 명령.

실행 (backend 폴더에서):
    python -m app.external.check

장소 10곳마다 혼잡도 지역, TourAPI contentid·이용 시간, 오디 이야기 제목을 보여 주고, 서울 행사 수를 센다.
키 값은 출력하지 않는다. 찾지 못한 장소는 places.json의
congestion_area(서울시 121장소 이름), tour(국문·영문 번호), odii(언어별 검색어)를 고쳐서 맞춘다.
"""

import logging

from app.core.config import get_settings
from app.external.odii import OdiiApi
from app.external.seoul import SeoulOpenApi
from app.external.tour import TourApi
from app.places.repository import PlaceRepository


def _short(text: str | None, n: int = 40) -> str:
    if not text:
        return "-"
    text = text.replace("\n", " ")
    return text if len(text) <= n else text[:n] + "…"


def main() -> None:
    logging.basicConfig(level=logging.WARNING, format="  ⚠️ %(message)s")
    settings = get_settings()
    seoul, tour, odii = SeoulOpenApi(settings.seoul_api_key), TourApi(settings.tour_api_key), OdiiApi(settings.tour_api_key)
    print(f"SEOUL_API_KEY: {'있음' if seoul.enabled else '없음'} / TOUR_API_KEY: {'있음' if tour.enabled else '없음'}\n")

    repo = PlaceRepository.from_file()
    for place in repo.list_places():
        ko, en = place.name["ko"], place.name.get("en", place.name["ko"])
        print(f"[{place.id}] {ko}")
        if seoul.enabled:
            reading = seoul.congestion(place.congestion_area or "")
            status = f"{reading.level} ({reading.area_name}, {reading.measured_at})" if reading else "❌ 못 받음 - congestion_area 이름 확인"
            print(f"  혼잡도   {place.congestion_area}: {status}")
        if tour.enabled:
            for lang, name in (("ko", ko), ("en", en)):
                pinned = place.tour_ids.get(lang)
                found = pinned or tour.find_content(name, lang)
                info = tour.operating_info(name, lang, pinned)
                cid = (found[0] + (" (적어 둔 번호)" if pinned else " (이름 검색)")) if found else "❌ 못 찾음"
                print(f"  TourAPI {lang} contentid={cid}  시간={_short(info.opening_hours if info else None)}")
        if tour.enabled:
            for lang, name in (("ko", ko), ("en", en)):
                story = odii.story(place.odii_keywords.get(lang) or name, lang)
                print(f"  오디    {lang} {'✅ ' + _short(story.title, 30) if story else '❌ 못 찾음'}"
                      f"{'  음원 있음' if story and story.audio_url else ''}")

    if seoul.enabled:
        print(f"\n서울 문화행사: {len(seoul.cultural_events())}건 받음")


if __name__ == "__main__":
    main()
