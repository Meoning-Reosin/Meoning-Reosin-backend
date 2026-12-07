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

# 추천 화면 칩: 축(시대·건물·종교)마다 지금 장소의 AI 태그를 tags 순서대로 몇 개까지 보여 줄지
CHIP_TAGS_PER_AXIS = int(os.getenv("CHIP_TAGS_PER_AXIS", "3"))

# --- 연결 설명 (API 19, RAG: 근거 문단 검색 + Azure OpenAI) ---
# 어떤 설명기를 쓸지: auto(Azure OpenAI 키·DB 주소가 다 있으면 rag, 아니면 template) / rag / template(예전 템플릿 문장)
EXPLAINER = os.getenv("RECOMMEND_EXPLAINER", "auto")


def _flag(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


# 근거 문단을 읽을 원본: place_paragraph.source (해설 = script, 나중에 장소 소개 = intro. AI 레포 load_paragraphs.py의 SOURCE와 같게)
RAG_SOURCE = os.getenv("RAG_PARAGRAPH_SOURCE", "script")
# 장소마다 LLM에게 줄 근거 문단 수 (칩이 있으면 칩과 가까운 순, 없으면 두 장소의 가장 가까운 짝 순)
RAG_TOP_K = int(os.getenv("RAG_TOP_K", "2"))
# 화면에 보이는 주제(topic) 글자 수 상한. 한국어가 아닌 화면에서는 LLM이 이 길이 안에서 주제를 화면 언어로 만든다
RAG_TOPIC_MAX_CHARS = int(os.getenv("RAG_TOPIC_MAX_CHARS", "30"))
# 설명 글자 수: 프롬프트로 요청하는 길이 (언어별)
RAG_MAX_CHARS = {"ko": int(os.getenv("RAG_MAX_CHARS_KO", "200")), "en": int(os.getenv("RAG_MAX_CHARS_EN", "400"))}
# 검증 상한 (언어별). 넘으면 검증 실패 → 대본 첫 문장으로 대체.
# 영어는 LLM이 요청 길이를 자주 넘겨서(운영 로그 436~532자, 12/7) 1.5배까지 받는다. 한국어는 요청 길이 그대로
RAG_CHECK_MAX_CHARS = {
    "ko": int(os.getenv("RAG_CHECK_MAX_CHARS_KO", str(RAG_MAX_CHARS["ko"]))),
    "en": int(os.getenv("RAG_CHECK_MAX_CHARS_EN", str(RAG_MAX_CHARS["en"] * 3 // 2))),
}
# 설명 안의 숫자(1885, 3층)가 인용한 문단에 있는지 확인할지 (LLM이 가장 쉽게 지어내는 것이 연도와 숫자)
RAG_CHECK_NUMBERS = _flag("RAG_CHECK_NUMBERS", True)

# Azure OpenAI 호출 (엔드포인트·키·배포 이름은 비밀값이라 app/core/config.py)
OPENAI_API_VERSION = "2024-10-21"  # REST 형식 버전 (AI 레포 embed_tags.py·load_paragraphs.py와 같게. 모델 버전 아님)
OPENAI_TIMEOUT_S = float(os.getenv("RAG_TIMEOUT_S", "20"))  # 길어지면 사용자가 기다리므로 짧게. 넘으면 대본 첫 문장으로 대체
OPENAI_TEMPERATURE = float(os.getenv("RAG_TEMPERATURE", "0.2"))
OPENAI_MAX_TOKENS = int(os.getenv("RAG_MAX_TOKENS", "600"))
EMBEDDING_DIM = 1536  # vector(1536)
