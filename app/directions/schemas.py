"""길 찾기 요청·응답 모양."""

from typing import Literal

from pydantic import BaseModel, Field

Source = Literal["tmap", "estimate"]  # tmap: 실제 걷는 길 / estimate: 직선거리 × 1.3 어림값 (TMAP을 못 받았을 때)


class MapLinks(BaseModel):
    naver_app: str = Field(description="네이버 지도 앱 도보 길찾기 (현재 위치 → 장소, nmap://). 앱이 없으면 열리지 않으니 naver로 대신 연다")
    naver_transit_app: str = Field(description="네이버 지도 앱 대중교통 길찾기 (현재 위치 → 장소, nmap://)")
    naver: str = Field(description="네이버 지도 웹에서 이 장소 열기 (앱이 없거나 PC일 때. 열린 화면에서 길찾기)")
    google: str = Field(description="Google 지도 도보 길 찾기 (영어 사용자용)")


class TransitLinks(BaseModel):
    """걷기엔 먼 구간(transit_recommended)의 대중교통 길찾기 링크 (앞 장소 → 이 장소). 키 없이 여는 링크."""

    naver_app: str = Field(description="네이버 지도 앱 대중교통 길찾기 (nmap://). 앱이 없으면 열리지 않으니 naver로 대신 연다")
    naver: str = Field(description="네이버 지도 웹에서 도착 장소 열기 (앱이 없거나 PC일 때)")


class DirectionsResponse(BaseModel):
    """14. 현재 위치 → 장소 (지금은 도보만. 대중교통(ODsay)은 배포 후 서버 IP 등록하고 붙인다)."""

    place_id: int
    mode: Literal["walk"]
    distance_m: int
    walk_minutes: int
    path: list[tuple[float, float]] = Field(description="[위도, 경도] 목록. 지도에 선으로 그린다")
    source: Source
    map_links: MapLinks


class Leg(BaseModel):
    from_place_id: int
    to_place_id: int
    distance_m: int
    walk_minutes: int
    path: list[tuple[float, float]]
    source: Source


class WalkRouteResponse(BaseModel):
    """63. 장소 여러 곳을 순서대로 걷는 길 (일정 동선, 공개 코스, 추천 코스)."""

    place_ids: list[int]
    legs: list[Leg]
    total_distance_m: int
    total_walk_minutes: int
    source: Source = Field(description="모든 구간이 tmap이면 tmap, 하나라도 어림값이면 estimate")
