"""모든 테스트 공통 설정.

바깥 공공 API(서울시, TourAPI, 오디, TMAP)와 Azure AI Vision·DB는 테스트에서 절대 진짜로 부르지 않는다.
.env에 키를 넣어 두어도 테스트가 인터넷이나 호출 수에 영향을 받지 않게, 키가 빈 클라이언트를 끼운다.
바깥 API를 시험하는 테스트(tests/external)는 가짜 HTTP 응답을 넣은 클라이언트를 따로 끼운다.
"""

import os

# .env에 STORAGE=db가 있어도 일반 테스트는 메모리 저장소로 돈다 (환경변수가 .env보다 우선).
# DB 저장소는 tests/db에서 TEST_DATABASE_URL을 줄 때만 따로 시험한다.
os.environ["STORAGE"] = "memory"

import pytest  # noqa: E402

from app.chatbot.rag import get_chat_rag
from app.external import deps
from app.external.odii import OdiiApi
from app.external.seoul import SeoulOpenApi
from app.external.tmap import TmapApi
from app.external.tour import TourApi
from app.main import app
from app.moderation.client import WordListModerator, get_moderator
from app.notifications.repository import NotificationRepository, get_notification_repository
from app.places.repository import get_place_repository
from app.recognitions.client import StubRecognizer, get_recognizer
from app.recommendations.explainer import get_explainer
from app.recommendations.scorer import CategoryAxisScorer, get_axis_scorer


@pytest.fixture(autouse=True)
def _no_real_external_apis():
    app.dependency_overrides[deps.get_seoul_api] = lambda: SeoulOpenApi("")
    app.dependency_overrides[deps.get_tour_api] = lambda: TourApi("")
    app.dependency_overrides[deps.get_odii_api] = lambda: OdiiApi("")
    app.dependency_overrides[deps.get_tmap_api] = lambda: TmapApi("")
    # .env에 Azure 키·DATABASE_URL이 있어도 진짜 인식기(Azure·DB)를 부르지 않게 임시 인식기를 끼운다
    app.dependency_overrides[get_recognizer] = lambda: StubRecognizer(get_place_repository())
    # 추천도 같다: DATABASE_URL이 있어도 장소 축 벡터(DB)를 읽지 않게 카테고리 점수를 끼운다
    app.dependency_overrides[get_axis_scorer] = lambda: CategoryAxisScorer(get_place_repository())
    # 연결 설명도 같다: Azure OpenAI 키·DATABASE_URL이 있어도 진짜 LLM·문단 DB를 부르지 않게 템플릿 설명(None)을 끼운다
    app.dependency_overrides[get_explainer] = lambda: None
    # 챗봇도 같다: 진짜 LLM·문단 DB를 부르지 않게 정해 둔 답만 쓴다 (RAG 답은 tests/chatbot/test_chatbot_rag.py가 가짜로 시험)
    app.dependency_overrides[get_chat_rag] = lambda: None
    # 비속어 검사도 같다: .env에 MODERATION_URL이 있어도 모델 서버를 부르지 않고 금칙어 목록만 쓴다
    app.dependency_overrides[get_moderator] = lambda: WordListModerator()
    notifications = NotificationRepository()  # 테스트마다 빈 알림함
    app.dependency_overrides[get_notification_repository] = lambda: notifications
    yield



@pytest.fixture
def extensions():
    """확장안(일정 채팅)을 이 테스트 동안만 켠다.

    일정 채팅은 app/main.py에 연결하지 않지만, 코드가 깨지지 않았는지 계속 확인하려고
    테스트하는 동안만 메시지·대화 목록 router를 붙인다.
    """
    from app.messages.router import conversations_router
    from app.messages.router import router as messages_router

    before = len(app.router.routes)
    app.include_router(messages_router)
    app.include_router(conversations_router)
    app.openapi_schema = None
    yield
    del app.router.routes[before:]
    app.openapi_schema = None
