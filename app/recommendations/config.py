"""다음 장소 추천 설정값. 환경변수로 바꿀 수 있다.

AI 파트 결정(11/29, 노션 "(2)카테고리 선택 개요"): 지금 장소에서 반경 안의 장소만 후보로 남긴다.
반경 기본값은 1km 제안. 임시 데이터는 10곳이 넓게 흩어져 있어서 반경 안에 후보가 너무 적으면
반경 밖에서 가까운 곳을 MIN_RESULTS개까지 채운다 (within_radius=false로 표시).
"""

import os

RADIUS_M = int(os.getenv("RECOMMEND_RADIUS_M", "1000"))
MIN_RESULTS = int(os.getenv("RECOMMEND_MIN_RESULTS", "3"))

# 어떤 점수 계산기를 쓸지: auto(DATABASE_URL이 있으면 vector, 없으면 category) / vector / category
SCORER = os.getenv("RECOMMEND_SCORER", "auto")

# 장소 축 벡터를 만든 임베딩 모델 (AI 레포 embed_tags.py의 EMBED_MODEL_VERSION과 같아야 비교할 수 있다)
EMBED_MODEL_VERSION = os.getenv("EMBED_MODEL_VERSION", "text-embedding-3-small")
