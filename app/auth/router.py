"""회원 API 주소 (router 층): 소셜 로그인(Google·카카오·네이버), 이메일 가입·로그인, 가입 마치기,
토큰 다시 받기, 로그아웃, 내 정보, 탈퇴.

소셜 로그인 흐름 ({provider} = google / kakao / naver)
1. 프론트가 브라우저를 GET /api/v1/auth/oauth/{provider}/start 로 보낸다.
2. 로그인 후 그 서비스가 GET /api/v1/auth/oauth/{provider}/callback 으로 돌려보낸다.
3. 이미 가입한 사람: 로그인 쿠키를 받고 프론트로 이동.
   처음인 사람: 가입용 쿠키를 받고 약관 동의 화면으로 이동 → POST /api/v1/auth/oauth/signup.
   콜백에서 문제가 생기면(취소, 같은 이메일이 이미 가입됨 등) FRONTEND_URL?login_error=코드(&provider=) 로 보낸다.
프론트 주소(FRONTEND_URL)가 비어 있으면 콜백은 결과를 JSON으로 보여준다(프론트 없이 확인하는 개발용).

이메일 가입·로그인은 /api/v1/auth/email/... (email_service.py 참고).

router가 하는 일: 요청에서 값 꺼내기 → service에게 시키기 → 결과를 쿠키·리디렉션·JSON으로 돌려주기.
판단(가입 조건, 토큰 검사 등)은 service.py에 있다.
"""

from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Cookie, Depends, File, Query, Response, UploadFile, status
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.concurrency import run_in_threadpool

from app.auth.email_codes import EmailCodeRepository, get_email_code_repository
from app.auth.email_service import EmailAuthService
from app.auth.google import GoogleOAuthClient, get_google_client
from app.auth.mailer import Mailer, get_mailer
from app.auth.profile_images import ALLOWED_TYPES, MAX_BYTES, ProfileImageStorage, get_profile_image_storage
from app.auth.repository import UserRepository, get_user_repository
from app.auth.schemas import (
    ChangePasswordRequest,
    ConsentsResponse,
    EmailCodeRequest,
    EmailLoginRequest,
    EmailSignupRequest,
    GoogleCallbackResponse,
    PasswordResetRequest,
    RefreshResponse,
    SignupRequest,
    UpdateConsentsRequest,
    UpdateMeRequest,
    UserResponse,
)
from app.auth.service import AuthService, CallbackResult, LoginTokens, to_consents_response, to_user_response
from app.auth.social import Provider, SocialClients, get_social_clients
from app.bookmarks.repository import BookmarkRepository, get_bookmark_repository
from app.itineraries.course_adds import CourseAddRepository, get_course_add_repository
from app.itineraries.repository import ItineraryRepository, get_itinerary_repository
from app.itineraries.members import MemberRepository, get_member_repository
from app.notifications.repository import NotificationRepository, get_notification_repository
from app.recognitions import errors as _recognition_errors  # noqa: F401  EMPTY_FILE 등록
from app.recognitions.convert import ImageConvertError, shrink_for_profile
from app.recognitions.image_type import detect_image_type
from app.recognitions.repository import RecognitionLogRepository, get_recognition_log_repository
from app.public_courses.repository import CourseBookmarkRepository, get_course_bookmark_repository
from app.core.config import Settings, get_settings
from app.core.deps import CurrentUser
from app.moderation.client import TextModerator, get_moderator
from app.core.errors import AppError, error_response, get_language
from app.core.security import (
    REFRESH_COOKIE,
    SIGNUP_COOKIE,
    STATE_COOKIE,
    clear_auth_cookies,
    clear_login_cookies,
    clear_signup_cookie,
    clear_state_cookie,
    set_access_cookie,
    set_refresh_cookie,
    set_signup_cookie,
    set_state_cookie,
)

# 주소 묶음 두 개. main.py에서 app.include_router()로 등록한다.
router = APIRouter(prefix="/api/v1/auth", tags=["auth"])  # 로그인·토큰
users_router = APIRouter(prefix="/api/v1/users", tags=["users"])  # 내 정보


def get_auth_service(
    settings: Annotated[Settings, Depends(get_settings)],
    repo: Annotated[UserRepository, Depends(get_user_repository)],
    bookmarks: Annotated[BookmarkRepository, Depends(get_bookmark_repository)],
    itineraries: Annotated[ItineraryRepository, Depends(get_itinerary_repository)],
    course_bookmarks: Annotated[CourseBookmarkRepository, Depends(get_course_bookmark_repository)],
    members: Annotated[MemberRepository, Depends(get_member_repository)],
    recognition_logs: Annotated[RecognitionLogRepository, Depends(get_recognition_log_repository)],
    profile_images: Annotated[ProfileImageStorage, Depends(get_profile_image_storage)],
    course_adds: Annotated[CourseAddRepository, Depends(get_course_add_repository)],
    notifications: Annotated[NotificationRepository, Depends(get_notification_repository)],
    moderator: Annotated[TextModerator, Depends(get_moderator)],
) -> AuthService:
    # 탈퇴할 때 함께 지울 다른 기능의 데이터 (Q-33). 일정을 지우면 그 사람의 공개 코스도 사라진다.
    # 다른 사람 일정에 참여한 기록은 지우고, 남긴 메시지는 '탈퇴한 사용자'로 남긴다.
    return AuthService(
        settings,
        repo,
        on_account_deleted=[
            bookmarks.delete_user,
            itineraries.delete_owned_by,
            course_bookmarks.delete_user,
            course_adds.delete_user,  # 코스 담긴 수 기록
            members.delete_user,
            recognition_logs.forget_user,  # 인식 기록은 남기고 회원 번호만 지움
            profile_images.delete_user,  # 올린 프로필 사진 파일
            notifications.delete_user,  # 받은 알림·알림 설정 (남의 알림 속 내 이름은 '탈퇴한 사용자')
        ],
        moderator=moderator,
    )


# 자주 쓰는 의존성을 짧은 이름으로 묶어 둔다.
# FastAPI가 요청마다 get_settings() 등을 불러 함수 인자로 넣어 준다(테스트에서는 가짜로 바꿔 끼울 수 있다).
SettingsDep = Annotated[Settings, Depends(get_settings)]
ServiceDep = Annotated[AuthService, Depends(get_auth_service)]
GoogleDep = Annotated[GoogleOAuthClient, Depends(get_google_client)]
SocialDep = Annotated[SocialClients, Depends(get_social_clients)]
LangDep = Annotated[str, Depends(get_language)]


def get_email_service(
    service: ServiceDep,
    codes: Annotated[EmailCodeRepository, Depends(get_email_code_repository)],
    mailer: Annotated[Mailer, Depends(get_mailer)],
) -> EmailAuthService:
    return EmailAuthService(service, codes, mailer)


EmailServiceDep = Annotated[EmailAuthService, Depends(get_email_service)]


def _set_login_cookies(response: Response, settings: Settings, tokens: LoginTokens) -> None:
    set_access_cookie(response, settings, tokens.access)
    set_refresh_cookie(response, settings, tokens.refresh)


def _with_query(url: str, **params: str) -> str:
    return f"{url}{'&' if '?' in url else '?'}{urlencode(params)}"


# ---------------------------------------------------------------- Google 로그인


@router.get("/oauth/google/start", status_code=status.HTTP_302_FOUND, response_class=RedirectResponse)
def google_start(settings: SettingsDep, service: ServiceDep, google: GoogleDep):
    """Google 로그인 화면으로 보낸다 (API 5-1). state·nonce는 서명된 쿠키에 담아 둔다."""
    try:
        url, state_token = service.start_google_login(google)
    except AppError as exc:  # 키가 없으면 프론트 로그인 화면으로 돌려보내 안내 (프론트 주소가 없으면 오류 JSON)
        return _callback_error(settings, exc.code.lower(), exc)
    response = RedirectResponse(url, status_code=status.HTTP_302_FOUND)
    set_state_cookie(response, settings, state_token)
    return response


@router.get(
    "/oauth/google/callback",
    response_model=GoogleCallbackResponse,
    responses={302: {"description": "프론트 주소가 설정돼 있으면 프론트로 이동"}},
)
async def google_callback(
    settings: SettingsDep,
    service: ServiceDep,
    google: GoogleDep,
    code: Annotated[str | None, Query()] = None,
    state: Annotated[str | None, Query()] = None,
    error: Annotated[str | None, Query()] = None,
    state_cookie: Annotated[str | None, Cookie(alias=STATE_COOKIE)] = None,
):
    """Google이 로그인 후 돌려보내는 주소 (API 5-2). 프론트가 직접 부르지 않는다."""
    # 사용자가 Google 화면에서 취소하면 code 대신 error=access_denied 가 온다.
    if error:
        return _callback_error(settings, error, AppError("GOOGLE_LOGIN_CANCELLED"))
    try:
        result = await service.finish_google_login(google, code=code, state=state, state_cookie=state_cookie)
    except AppError as exc:
        return _callback_error(settings, exc.code.lower(), exc)
    return _callback_response(settings, result)


# ---------------------------------------------------------------- 카카오·네이버 로그인


@router.get("/oauth/{provider}/start", status_code=status.HTTP_302_FOUND, response_class=RedirectResponse)
def social_start(provider: Provider, settings: SettingsDep, service: ServiceDep, social: SocialDep):
    """카카오·네이버 로그인 화면으로 보낸다 (API 5-1과 같은 방식)."""
    try:
        url, state_token = service.start_social_login(social.get(provider))
    except AppError as exc:
        return _callback_error(settings, exc.code.lower(), exc)
    response = RedirectResponse(url, status_code=status.HTTP_302_FOUND)
    set_state_cookie(response, settings, state_token)
    return response


@router.get(
    "/oauth/{provider}/callback",
    response_model=GoogleCallbackResponse,
    responses={302: {"description": "프론트 주소가 설정돼 있으면 프론트로 이동"}},
)
async def social_callback(
    provider: Provider,
    settings: SettingsDep,
    service: ServiceDep,
    social: SocialDep,
    code: Annotated[str | None, Query()] = None,
    state: Annotated[str | None, Query()] = None,
    error: Annotated[str | None, Query()] = None,
    state_cookie: Annotated[str | None, Cookie(alias=STATE_COOKIE)] = None,
):
    """카카오·네이버가 로그인 후 돌려보내는 주소. 프론트가 직접 부르지 않는다."""
    # 동의 화면에서 취소하면 error=access_denied (네이버는 error_description도 옴)
    if error:
        return _callback_error(settings, "access_denied", AppError("OAUTH_LOGIN_CANCELLED"))
    try:
        result = await service.finish_social_login(social.get(provider), code=code, state=state, state_cookie=state_cookie)
    except AppError as exc:
        return _callback_error(settings, exc.code.lower(), exc)
    return _callback_response(settings, result)


def _callback_error(settings: Settings, login_error: str, exc: AppError) -> Response:
    """콜백 실패: 프론트 주소가 있으면 ?login_error=코드(&provider=)로 보내고, 없으면(개발용) 오류 JSON."""
    if not settings.frontend_url:
        raise exc
    params = {"login_error": login_error, **{k: str(v) for k, v in exc.extra.items()}}
    response = RedirectResponse(_with_query(settings.frontend_url, **params), status.HTTP_302_FOUND)
    clear_state_cookie(response, settings)
    return response


def _callback_response(settings: Settings, result: CallbackResult) -> Response:
    """콜백 성공: 기존 회원은 로그인 쿠키, 신규 회원은 가입 쿠키를 담아 프론트로 보낸다."""
    if result.user:
        body = GoogleCallbackResponse(
            status="logged_in", email=result.user.email, name=result.user.nickname, user=to_user_response(result.user)
        )
        target = settings.frontend_url
    else:
        body = GoogleCallbackResponse(status="signup_required", email=result.email, name=result.name)
        target = settings.frontend_signup_url or settings.frontend_url

    # 프론트 주소가 있으면 그리로 이동, 없으면(개발 중) 결과를 JSON으로 보여준다.
    response: Response
    if target:
        response = RedirectResponse(target, status_code=status.HTTP_302_FOUND)
    else:
        response = JSONResponse(body.model_dump(mode="json"))

    # 쿠키 담기: 기존 회원은 로그인 토큰, 신규 회원은 가입 토큰
    if result.tokens:
        _set_login_cookies(response, settings, result.tokens)
        clear_signup_cookie(response, settings)
    else:
        set_signup_cookie(response, settings, result.signup_token)
    clear_state_cookie(response, settings)
    return response


@router.post("/oauth/signup", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def signup(
    body: SignupRequest,
    response: Response,
    settings: SettingsDep,
    service: ServiceDep,
    signup_cookie: Annotated[str | None, Cookie(alias=SIGNUP_COOKIE)] = None,
):
    """소셜 로그인을 처음 한 사람이 약관에 동의하고 가입을 마친다 (API 6). Google·카카오·네이버 공통."""
    user, tokens = service.signup(body, signup_cookie)
    _set_login_cookies(response, settings, tokens)
    clear_signup_cookie(response, settings)
    return to_user_response(user)


# ---------------------------------------------------------------- 이메일 가입·로그인


@router.post("/email/signup/code", status_code=status.HTTP_204_NO_CONTENT)
def email_signup_code(body: EmailCodeRequest, emails: EmailServiceDep, lang: LangDep):
    """가입 인증 코드를 메일로 보낸다. 60초에 한 번, 1시간에 5번까지. 이미 가입된 이메일이면 409 + provider."""
    emails.send_signup_code(body.email, lang)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/email/signup", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def email_signup(body: EmailSignupRequest, response: Response, settings: SettingsDep, emails: EmailServiceDep):
    """인증 코드 + 비밀번호 + 닉네임 + 약관 동의로 가입하고 바로 로그인한다."""
    user, tokens = emails.signup(body)
    _set_login_cookies(response, settings, tokens)
    return to_user_response(user)


@router.post("/email/login", response_model=UserResponse)
def email_login(body: EmailLoginRequest, response: Response, settings: SettingsDep, emails: EmailServiceDep):
    """이메일·비밀번호로 로그인한다. 5번 틀리면 10분 잠금 (429 + retry_after)."""
    user, tokens = emails.login(body.email, body.password)
    _set_login_cookies(response, settings, tokens)
    return to_user_response(user)


@router.post("/email/password-reset/code", status_code=status.HTTP_204_NO_CONTENT)
def password_reset_code(body: EmailCodeRequest, emails: EmailServiceDep, lang: LangDep):
    """비밀번호 재설정 코드를 보낸다. 가입하지 않은 이메일이어도 204 (가입 여부를 알 수 없게)."""
    emails.send_reset_code(body.email, lang)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/email/password-reset", status_code=status.HTTP_204_NO_CONTENT)
def password_reset(body: PasswordResetRequest, emails: EmailServiceDep):
    """코드가 맞으면 비밀번호를 바꾸고 모든 기기의 로그인을 끊는다. 새 비밀번호로 다시 로그인한다."""
    emails.reset_password(body.email, body.code, body.new_password)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------- 토큰


@router.post("/refresh", response_model=RefreshResponse)
def refresh(
    settings: SettingsDep,
    service: ServiceDep,
    lang: Annotated[str, Depends(get_language)],
    refresh_cookie: Annotated[str | None, Cookie(alias=REFRESH_COOKIE)] = None,
):
    """액세스 토큰이 만료됐을 때 새 토큰을 받는다 (API 7)."""
    try:
        tokens = service.refresh(refresh_cookie)
    except AppError as error:
        # 쓸 수 없는 리프레시 토큰이면 남은 로그인 쿠키도 지워서, 프론트가 로그인 화면으로 가게 한다.
        # 가입 쿠키는 지우지 않는다: 가입 화면에서도 프론트가 로그인 확인 → refresh 를 부르기 때문이다.
        response = error_response(error, lang)
        clear_login_cookies(response, settings)
        return response
    body = RefreshResponse(expires_in=settings.access_token_minutes * 60)
    response = JSONResponse(body.model_dump())
    _set_login_cookies(response, settings, tokens)
    return response


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    settings: SettingsDep,
    service: ServiceDep,
    refresh_cookie: Annotated[str | None, Cookie(alias=REFRESH_COOKIE)] = None,
):
    """로그아웃 (API 8). 이미 로그아웃됐거나 토큰이 만료된 상태에서 불러도 204로 끝난다."""
    service.logout(refresh_cookie)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_auth_cookies(response, settings)
    return response


# ---------------------------------------------------------------- 내 정보


@users_router.get("/me", response_model=UserResponse)
def read_me(user: CurrentUser):
    """내 정보 보기 (API 9)."""
    return to_user_response(user)


@users_router.patch("/me", response_model=UserResponse)
def update_me(body: UpdateMeRequest, user: CurrentUser, service: ServiceDep):
    """닉네임·언어 고치기 (API 10). 보낸 값만 바뀐다."""
    return to_user_response(service.update_me(user, body.model_dump(exclude_none=True)))


ProfileStorageDep = Annotated[ProfileImageStorage, Depends(get_profile_image_storage)]


@users_router.put("/me/profile-image", response_model=UserResponse)
async def put_profile_image(
    user: CurrentUser,
    service: ServiceDep,
    storage: ProfileStorageDep,
    image: Annotated[UploadFile, File(description="jpeg / png / webp / heic, 5MB까지 (긴 변 512px JPEG로 줄여 저장, 작은 사진은 그대로)")],
):
    """프로필 사진 바꾸기 (API 41). 저장하고 새 사진 주소가 담긴 내 정보를 돌려준다. 예전 사진은 지운다."""
    data = await image.read(MAX_BYTES + 1)
    if not data:
        raise AppError("EMPTY_FILE")
    if len(data) > MAX_BYTES:
        raise AppError("PROFILE_IMAGE_TOO_LARGE")
    # 작은 원으로만 보여서 긴 변 512px JPEG로 줄여 저장한다. 아이폰 HEIC는 브라우저가 못 보여 줘서 늘 JPEG로 (스레드에서)
    try:
        data = await run_in_threadpool(shrink_for_profile, data)
    except ImageConvertError as e:
        raise AppError("PROFILE_IMAGE_UNSUPPORTED") from e
    kind = detect_image_type(data)
    if kind not in ALLOWED_TYPES:
        raise AppError("PROFILE_IMAGE_UNSUPPORTED")
    url = storage.save(user.id, data, ALLOWED_TYPES[kind])
    storage.delete(user.profile_image_url)
    return to_user_response(service.update_me(user, {"profile_image_url": url}))


@users_router.delete("/me/profile-image", response_model=UserResponse)
def delete_profile_image(user: CurrentUser, service: ServiceDep, storage: ProfileStorageDep):
    """프로필 사진 지우기 (API 42). 화면은 기본 해치 이미지를 보여 준다. Google 사진도 지운 것으로 본다."""
    storage.delete(user.profile_image_url)
    return to_user_response(service.update_me(user, {"profile_image_url": None}))


@users_router.put("/me/password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(body: ChangePasswordRequest, user: CurrentUser, settings: SettingsDep, emails: EmailServiceDep):
    """비밀번호 바꾸기 (이메일 회원). 다른 기기의 로그인은 끊고, 지금 기기는 새 로그인 쿠키로 계속 쓴다."""
    tokens = emails.change_password(user, body.current_password, body.new_password)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    _set_login_cookies(response, settings, tokens)
    return response


@users_router.delete("/me", status_code=status.HTTP_204_NO_CONTENT)
async def delete_me(user: CurrentUser, settings: SettingsDep, service: ServiceDep, social: SocialDep):
    """회원 탈퇴 (API 40). 카카오·네이버는 연결도 끊는다. 회원 정보와 토큰을 바로 지우고 로그인 쿠키를 지운다."""
    await service.unlink_social(user, social)
    service.delete_account(user)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_auth_cookies(response, settings)
    return response


@users_router.get("/me/consents", response_model=ConsentsResponse)
def read_consents(user: CurrentUser):
    """내 동의 상태 보기 (설정 화면용)."""
    return to_consents_response(user)


@users_router.patch("/me/consents", response_model=ConsentsResponse)
def update_consents(body: UpdateConsentsRequest, user: CurrentUser, service: ServiceDep):
    """선택 동의(위치·카메라·사진 학습) 바꾸기 (API 43). 필수 동의는 탈퇴로만 철회한다."""
    return to_consents_response(service.update_consents(user, body.model_dump(exclude_none=True)))
