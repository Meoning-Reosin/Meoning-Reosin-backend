"""해치 챗봇 설정값. 환경변수로 바꿀 수 있다.

근거 문단(place_paragraph)과 임베딩 모델은 연결 설명(app/recommendations)과 같은 것을 쓴다.
"""

import os

from app.recommendations import config as rec_config

# 직접 쓴 질문에 어떻게 답할지: auto(Azure OpenAI 키·DB 주소가 다 있으면 rag, 아니면 rule) / rag / rule(정해 둔 답만)
ANSWERER = os.getenv("CHAT_ANSWERER", "auto")

# 근거 문단: 연결 설명과 같은 원본·임베딩 모델 (같아야 문단 벡터와 비교할 수 있다)
SOURCE = rec_config.RAG_SOURCE
EMBED_MODEL_VERSION = rec_config.EMBED_MODEL_VERSION

# LLM에게 줄 근거 문단 수. 기준 장소(장소 화면에서 열었거나 글에 나온 장소)가 있으면 그 장소 문단 PLACE_K개를 먼저 넣는다
TOP_K = int(os.getenv("CHAT_RAG_TOP_K", "5"))
PLACE_K = int(os.getenv("CHAT_RAG_PLACE_K", "2"))

# 답 글자 수 상한 (언어별). 넘으면 검증 실패 → 정해 둔 답으로 대체
MAX_CHARS = {"ko": int(os.getenv("CHAT_MAX_CHARS_KO", "300")), "en": int(os.getenv("CHAT_MAX_CHARS_EN", "600"))}

# 앞선 대화를 몇 개까지 LLM에게 줄지 (질문·답 하나씩이 2개). 대화는 저장하지 않고 앱이 보내 준다 (Q-24)
HISTORY_TURNS = int(os.getenv("CHAT_HISTORY_TURNS", "4"))
HISTORY_MAX_CHARS = 500  # 앞선 대화 한 개를 LLM에게 줄 때 자르는 길이

# 답 안의 숫자(연도 등)가 인용한 문단이나 질문에 있는지 확인할지
CHECK_NUMBERS = rec_config.RAG_CHECK_NUMBERS

# [장소 정보](운영 시간·입장료·주소)를 줄 장소 수 상한. 기준 장소 + 찾은 문단의 장소
INFO_PLACES = int(os.getenv("CHAT_INFO_PLACES", "3"))
