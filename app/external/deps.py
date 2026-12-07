"""바깥 API 클라이언트를 서버 전체에서 하나씩만 만들어 함께 쓴다 (캐시를 나눠 쓰려고).

라우터에서는 Depends(get_seoul_api) 처럼 받는다. 테스트에서는 dependency_overrides로 가짜를 끼운다.
"""

from functools import lru_cache

from app.core.config import get_settings
from app.external.odii import OdiiApi
from app.external.seoul import SeoulOpenApi
from app.external.tmap import TmapApi
from app.external.tour import TourApi
from app.external.walk_store import default_walk_store


@lru_cache
def get_seoul_api() -> SeoulOpenApi:
    return SeoulOpenApi(get_settings().seoul_api_key)


@lru_cache
def get_tour_api() -> TourApi:
    return TourApi(get_settings().tour_api_key)


@lru_cache
def get_odii_api() -> OdiiApi:
    return OdiiApi(get_settings().tour_api_key)


@lru_cache
def get_tmap_api() -> TmapApi:
    return TmapApi(get_settings().tmap_key, store=default_walk_store())  # 받은 길은 DB(walk_paths)에도 기억
