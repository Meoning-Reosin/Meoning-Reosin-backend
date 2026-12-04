"""지도 앱 링크 (12/4 결정: 카카오맵 링크는 쓰지 않고 네이버 지도로 통일. 앱 안의 지도도 네이버 지도라서).

키가 필요 없는 링크만 만든다. 누르면 네이버 지도가 열리고, 경로는 네이버 지도가 찾는다.
- naver_app: 네이버 지도 앱 URL Scheme (공식 문서: NCP "Maps URL Scheme"). 출발·도착을 채운 길찾기 화면이 열린다.
  앱이 깔린 휴대폰에서만 열리므로, 화면은 안 열리면 naver(웹)로 대신 연다.
- naver: 네이버 지도 웹에서 도착 장소 검색 (앱이 없거나 PC일 때). 열린 화면에서 길찾기를 누른다.
  웹 길찾기 주소(map.naver.com/p/directions/...)는 공식 형식이 없어서 쓰지 않는다.
"""

from typing import Literal
from urllib.parse import quote, urlencode

from app.core.config import get_settings
from app.directions.schemas import TransitLinks

NaverMode = Literal["walk", "public", "car"]  # 도보 / 대중교통 / 자동차
DEFAULT_APPNAME = "walkcreatorcrew"  # URL Scheme에 꼭 넣어야 하는 부르는 쪽 이름 (없으면 앱이 무시함)


def naver_app_route(
    start: tuple[float, float], start_name: str, end: tuple[float, float], end_name: str, mode: NaverMode
) -> str:
    query = urlencode(
        {
            "slat": start[0], "slng": start[1], "sname": start_name,
            "dlat": end[0], "dlng": end[1], "dname": end_name,
            "appname": get_settings().frontend_url or DEFAULT_APPNAME,
        },
        quote_via=quote,
    )
    return f"nmap://route/{mode}?{query}"


def naver_web_search(name: str) -> str:
    return f"https://map.naver.com/p/search/{quote(name)}"


def transit_links(a, b) -> TransitLinks:
    """걷기엔 먼 구간(a → b)에서 보여 줄 대중교통 길찾기 링크. a, b는 장소(Place)."""
    a_name, b_name = a.name.get("ko", ""), b.name.get("ko", "")
    return TransitLinks(
        naver_app=naver_app_route((a.lat, a.lng), a_name, (b.lat, b.lng), b_name, "public"),
        naver=naver_web_search(b_name),
    )
