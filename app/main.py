"""앱 시작점.

여기서 하는 일
1. 공통 오류 처리 등록: 어느 기능에서든 AppError를 던지면 {"detail": {"code", "message"}}로 응답
2. CORS 설정: 다른 주소(프론트)에서 쿠키를 함께 보내며 API를 부를 수 있게 허용
3. 기능별 라우터(주소 묶음) 등록
4. 관광지 사진 파일 내보내기 (/api/v1/media/places/1.jpg)

새 기능을 만들면 그 폴더의 router를 아래에 include_router로 추가한다.
"""

from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles

from app.auth.profile_images import media_router as profile_media_router
from app.auth.router import router as auth_router
from app.auth.router import users_router
from app.bookmarks.router import router as bookmarks_router
from app.chatbot.router import router as chatbot_router
from app.core.config import get_settings
from app.core.errors import AppError, app_error_handler
from app.directions.router import places_router as directions_router
from app.directions.router import routes_router
from app.events.router import router as events_router
from app.invites.router import itinerary_router as invite_itinerary_router
from app.invites.router import router as invites_router
from app.itineraries.router import router as itineraries_router
from app.languages.router import router as languages_router
from app.notifications.router import router as notifications_router
from app.notifications.router import settings_router as notification_settings_router
from app.places.router import categories_router, courses_router, places_router
from app.public_courses.router import bookmarked_router as bookmarked_courses_router
from app.public_courses.router import publication_router
from app.public_courses.router import router as public_courses_router
from app.course_feed.router import router as course_feed_router
from app.recognitions.router import router as recognitions_router
from app.recommendations.router import router as recommendations_router

from app.media.router import router as media_router

app = FastAPI(title="워크크 API")

app.add_exception_handler(AppError, app_error_handler)

# 응답 압축: 1KB 넘는 JSON을 gzip으로 줄인다 (장소 100개 54KB → 약 7KB). 브라우저가 알아서 푼다.
app.add_middleware(GZipMiddleware, minimum_size=1000)

# 허용할 프론트 주소는 .env의 CORS_ORIGINS.
_origins = get_settings().cors_origin_list
if _origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

# --- 기능별 라우터 ---
app.include_router(languages_router)  # 지원 언어
app.include_router(auth_router)  # 회원: 로그인·토큰
app.include_router(users_router)  # 회원: 내 정보
app.include_router(recognitions_router)  # 사진 인식
app.include_router(places_router)  # 관광지
app.include_router(categories_router)  # 카테고리
app.include_router(courses_router)  # 추천 코스
app.include_router(course_feed_router)  # 전체 코스 (추천 + 공개)
# 맞춤코스(app/custom_courses)는 확장안이라 연결하지 않는다 (12-06 서비스에서 뺌, 코드는 남김).
# 다시 켜려면: from app.custom_courses.router import router as custom_courses_router
#              app.include_router(custom_courses_router)
app.include_router(events_router)  # 서울 행사 소식
app.include_router(chatbot_router)  # 해치 챗봇
app.include_router(recommendations_router)  # 다음 장소 추천, 연결 설명
app.include_router(directions_router)  # 길 찾기 (현재 위치 → 장소)
app.include_router(routes_router)  # 장소 여러 곳 걷는 길
app.include_router(bookmarked_courses_router)  # 찜한 공개 코스 (/bookmarks/courses)
app.include_router(bookmarks_router)  # 찜
app.include_router(itineraries_router)  # 여행 일정
app.include_router(publication_router)  # 일정 공개·비공개
app.include_router(invite_itinerary_router)  # 초대 링크, 함께하는 사람, 나가기
app.include_router(invites_router)  # 초대 미리보기·참여
app.include_router(public_courses_router)  # 공개 코스
# 일정 채팅(app/messages: 메시지, 대화 목록, 실시간 연결)은 확장안이라 연결하지 않는다 (12-06, 코드는 남김).
# 채팅이 없으니 새 메시지 알림(type "message")도 생기지 않는다. 나머지 알림(참여·나감·일정 삭제)은 그대로.
# 다시 켜려면: from app.messages.router import conversations_router, router as messages_router
#              app.include_router(messages_router); app.include_router(conversations_router)
app.include_router(notifications_router)  # 알림
app.include_router(notification_settings_router)  # 알림 설정 (/users/me/notification-settings)

# --- 관광지 사진 (임시) ---
# app/places/data/images/{장소 번호}.jpg 를 /api/v1/media/places/{장소 번호}.jpg 로 내보낸다.
# /api 아래에 두어서 프론트 개발 프록시와 배포 리버스 프록시 설정을 그대로 쓴다.
# TODO(인프라): Azure Blob Storage 가 생기면 사진을 그쪽에 올리고 places.json 의 주소만 Blob 주소로 바꾼다.
_PLACE_IMAGES = Path(__file__).parent / "places" / "data" / "images"
app.mount("/api/v1/media/places", StaticFiles(directory=_PLACE_IMAGES), name="place-images")

# --- 프로필 사진 (app/auth/profile_images.py: 배포 서버는 Blob, 로컬은 서버 폴더). 아래 media_router보다 먼저 ---
app.include_router(profile_media_router)
app.include_router(media_router)

@app.get("/health")
def health():
    return {"status": "ok"}
