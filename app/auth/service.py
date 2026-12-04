"""회원 기능의 업무 규칙 (service 층).

여기서 하는 일: 로그인 시작 값(state, nonce) 만들기, Google·카카오·네이버 결과 확인, 가입 조건 확인,
닉네임 정하기, 토큰 발급·교체·폐기, 내 정보·동의 바꾸기, 탈퇴(카카오·네이버 연결 끊기 포함).
이메일 가입·로그인은 email_service.py.

같은 이메일이 이미 다른 방법으로 가입돼 있으면 새 가입을 막고 그 방법을 알려 준다 (EMAIL_ALREADY_USED).
한 사람이 계정 두 개를 갖지 않게 하려는 것. 이메일이 없는 카카오 계정은 비교하지 않는다.

이 층의 규칙:
- 쿠키, 리디렉션 같은 HTTP 일은 모른다. 토큰 "값"만 만들어 돌려주고, 쿠키에 담는 일은 router가 한다.
- 데이터를 어디에 저장하는지 모른다. UserRepository에게 맡긴다.
- 문제가 생기면 AppError(code)를 던진다.
"""

import logging
import secrets
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import timedelta

from app.auth import errors as _errors  # noqa: F401  오류 코드 등록
from app.auth.google import GoogleAuthError, GoogleEmailNotVerified, GoogleOAuthClient
from app.auth.repository import CONSENT_TYPES, User, UserRepository
from app.auth.schemas import ConsentsResponse, SignupRequest, UserResponse
from app.core.config import Settings
from app.core.errors import AppError
from app.auth.social import SocialAuthError, SocialClients, SocialOAuthClient
from app.core.security import TokenError, create_token, decode_token
from app.moderation.client import TextModerator, WordListModerator, check_text, is_blocked

logger = logging.getLogger(__name__)


@dataclass
class LoginTokens:
    access: str
    refresh: str


@dataclass
class CallbackResult:
    """소셜 로그인 콜백 결과. user가 있으면 기존 회원(바로 로그인), 없으면 신규(가입 필요)."""

    provider: str
    email: str | None
    name: str
    user: User | None
    tokens: LoginTokens | None  # 기존 회원일 때만
    signup_token: str | None  # 신규 회원일 때만


class AuthService:
    def __init__(
        self,
        settings: Settings,
        repo: UserRepository,
        on_account_deleted: Sequence[Callable[[int], None]] = (),
        moderator: TextModerator | None = None,
    ) -> None:
        """on_account_deleted: 탈퇴할 때 부를 함수 목록. 각 함수는 회원 번호를 받아 그 회원의 데이터를 지운다.

        회원 기능이 찜·일정 기능을 직접 알지 않도록, 지우는 방법은 바깥(router)에서 넣어 준다.
        """
        self.settings = settings
        self.repo = repo
        self.on_account_deleted = on_account_deleted
        self.moderator = moderator or WordListModerator()  # 닉네임 비속어 검사

    # ------------------------------------------------------------------ Google 로그인
    def start_google_login(self, google: GoogleOAuthClient) -> tuple[str, str]:
        """(Google 로그인 주소, state 쿠키에 담을 서명된 토큰)을 돌려준다 (API 5-1).

        state: 위조 요청을 막는 값. 콜백에서 Google이 돌려준 값과 쿠키 속 값이 같아야 한다.
        nonce: ID 토큰을 재사용하지 못하게 하는 값. Google이 ID 토큰 안에 그대로 넣어 준다.
        """
        if not self.settings.google_configured:
            raise AppError("GOOGLE_NOT_CONFIGURED")
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        state_token, _ = create_token(
            self.settings, "oauth_state", "google", timedelta(minutes=10), extra={"state": state, "nonce": nonce}
        )
        return google.build_authorization_url(state, nonce), state_token

    async def finish_google_login(
        self, google: GoogleOAuthClient, *, code: str | None, state: str | None, state_cookie: str | None
    ) -> CallbackResult:
        """Google 콜백 처리 (API 5-2): state 확인 → 코드 교환 → ID 토큰 검증 → 회원 찾기."""
        # 1) start에서 쿠키에 넣어 둔 state와 Google이 돌려준 state가 같은지 확인한다.
        #    compare_digest는 비교 시간으로 값을 추측하지 못하게 하는 안전한 비교 함수다.
        try:
            saved = decode_token(self.settings, state_cookie, "oauth_state")
        except TokenError:
            raise AppError("INVALID_STATE")
        # 카카오·네이버 로그인을 시작하며 받은 state 쿠키(nonce 없음)는 여기서 쓸 수 없다
        if saved.get("sub") != "google" or "nonce" not in saved:
            raise AppError("INVALID_STATE")
        if not code or not state or not secrets.compare_digest(state, saved["state"]):
            raise AppError("INVALID_STATE")

        # 2) code → ID 토큰 교환, ID 토큰 검증 (Google과 통신)
        try:
            id_token = await google.exchange_code(code)
            profile = await google.verify_id_token(id_token, saved["nonce"])
        except GoogleEmailNotVerified:
            raise AppError("GOOGLE_EMAIL_NOT_VERIFIED")
        except GoogleAuthError:
            raise AppError("GOOGLE_AUTH_FAILED")

        # 3) 회원 찾기 또는 가입 토큰 만들기 (카카오·네이버와 같은 방법)
        return self._after_identity("google", profile.sub, profile.email, profile.name, profile.picture, None)

    # ------------------------------------------------------------------ 카카오·네이버 로그인
    def start_social_login(self, client: SocialOAuthClient) -> tuple[str, str]:
        """(로그인 화면 주소, state 쿠키에 담을 서명된 토큰). state에 공급자 이름도 넣어 다른 콜백에 못 쓰게 한다."""
        if not self.settings.oauth_configured(client.provider):
            raise AppError("OAUTH_NOT_CONFIGURED")
        state = secrets.token_urlsafe(32)
        state_token, _ = create_token(
            self.settings, "oauth_state", client.provider, timedelta(minutes=10), extra={"state": state}
        )
        return client.build_authorization_url(state), state_token

    async def finish_social_login(
        self, client: SocialOAuthClient, *, code: str | None, state: str | None, state_cookie: str | None
    ) -> CallbackResult:
        """카카오·네이버 콜백: state 확인 → 코드 교환 → 사용자 정보 → 회원 찾기."""
        try:
            saved = decode_token(self.settings, state_cookie, "oauth_state")
        except TokenError:
            raise AppError("INVALID_STATE")
        if saved.get("sub") != client.provider or not code or not state:
            raise AppError("INVALID_STATE")
        if not secrets.compare_digest(state, saved["state"]):
            raise AppError("INVALID_STATE")
        try:
            tokens = await client.exchange_code(code, state)
            profile = await client.fetch_profile(tokens)
        except SocialAuthError as exc:
            logger.warning("%s 로그인 실패: %s", client.provider, exc)
            raise AppError("OAUTH_AUTH_FAILED")
        return self._after_identity(
            profile.provider, profile.id, profile.email, profile.name, profile.picture, profile.refresh_token
        )

    def _after_identity(
        self,
        provider: str,
        provider_user_id: str,
        email: str | None,
        name: str,
        picture: str | None,
        oauth_refresh: str | None,
    ) -> CallbackResult:
        """그 서비스의 고유번호로 가입한 적이 있으면 로그인, 없으면 10분짜리 가입 토큰. 이메일은 바뀔 수 있어 쓰지 않는다."""
        user = self.repo.get_by_provider(provider, provider_user_id)
        if user:
            if oauth_refresh:  # 새 리프레시 토큰을 받았으면 바꿔 둔다 (탈퇴 때 연결 끊기용)
                user = self.repo.update(user.id, oauth_refresh_token=oauth_refresh) or user
            return CallbackResult(provider, email, name, user, self.issue_tokens(user), None)

        self.ensure_email_free(email)
        # 아직 회원이 아니므로 다른 API는 쓸 수 없고, 가입 마치기(signup)에만 쓴다.
        signup_token, _ = create_token(
            self.settings,
            "signup",
            provider_user_id,
            timedelta(minutes=self.settings.signup_token_minutes),
            extra={"provider": provider, "email": email, "name": name, "picture": picture, "oauth_refresh": oauth_refresh},
        )
        return CallbackResult(provider, email, name, None, None, signup_token)

    def ensure_email_free(self, email: str | None) -> None:
        if not email:
            return
        other = self.repo.get_by_email(email)
        if other:
            raise AppError("EMAIL_ALREADY_USED", provider=other.provider)

    def signup(self, body: SignupRequest, signup_cookie: str | None) -> tuple[User, LoginTokens]:
        """소셜 로그인 후 약관 동의로 가입을 마친다 (API 6). Google·카카오·네이버 공통."""
        try:
            claims = decode_token(self.settings, signup_cookie, "signup")
        except TokenError:
            raise AppError("SIGNUP_TOKEN_INVALID")
        if not (body.agree_terms and body.agree_privacy):
            raise AppError("TERMS_REQUIRED")
        check_text(self.moderator, body.nickname, "nickname")  # 직접 고른 닉네임은 막고 다시 입력받는다
        provider = claims.get("provider", "google")
        existing = self.repo.get_by_provider(provider, claims["sub"])
        if existing is None:
            self.ensure_email_free(claims.get("email"))  # 가입 토큰을 받은 뒤 10분 사이에 누가 가입했을 수도 있음

        user = self.repo.create(
            provider=provider,
            provider_user_id=claims["sub"],
            email=claims.get("email"),
            nickname=self._safe_nickname(body.nickname, claims),
            profile_image_url=claims.get("picture"),
            language=body.language,
            consents=consents_from(body),
            terms_version=body.terms_version,
            oauth_refresh_token=claims.get("oauth_refresh"),
        )
        return user, self.issue_tokens(user)

    # ------------------------------------------------------------------ 토큰
    def issue_tokens(self, user: User) -> LoginTokens:
        """액세스·리프레시 토큰을 만들고, 리프레시 토큰 번호(jti)를 저장해 둔다(나중에 폐기할 수 있게)."""
        s = self.settings
        access, _ = create_token(s, "access", str(user.id), timedelta(minutes=s.access_token_minutes))
        refresh, claims = create_token(s, "refresh", str(user.id), timedelta(days=s.refresh_token_days))
        self.repo.save_refresh_token(claims["jti"], user.id, claims["exp"])
        return LoginTokens(access=access, refresh=refresh)

    def refresh(self, refresh_cookie: str | None) -> LoginTokens:
        """리프레시 토큰으로 새 토큰을 받는다 (API 7).

        쓴 리프레시 토큰은 폐기하고 새 리프레시 토큰도 함께 준다(도난 피해를 줄이기 위해).
        """
        try:
            claims = decode_token(self.settings, refresh_cookie, "refresh")
            user_id = int(claims["sub"])
        except (TokenError, ValueError):
            raise AppError("REFRESH_TOKEN_INVALID")
        user = self.repo.get(user_id)
        if user is None or not self.repo.is_refresh_token_active(claims["jti"], user_id):
            raise AppError("REFRESH_TOKEN_INVALID")
        self.repo.revoke_refresh_token(claims["jti"])
        return self.issue_tokens(user)

    def logout(self, refresh_cookie: str | None) -> None:
        """리프레시 토큰을 폐기한다 (API 8). 토큰이 없거나 틀려도 조용히 끝낸다."""
        try:
            claims = decode_token(self.settings, refresh_cookie, "refresh")
        except TokenError:
            return
        self.repo.revoke_refresh_token(claims["jti"])

    # ------------------------------------------------------------------ 내 정보
    def update_me(self, user: User, changes: dict) -> User:
        """닉네임·언어 고치기 (API 10). 보낸 값만 바뀐다."""
        if not changes:
            return user
        if "nickname" in changes:
            check_text(self.moderator, changes["nickname"], "nickname")
        return self.repo.update(user.id, **changes) or user

    def update_consents(self, user: User, changes: dict[str, bool]) -> User:
        """선택 동의 바꾸기 (API 43)."""
        if not changes:
            return user
        return self.repo.update_consents(user.id, changes) or user

    async def unlink_social(self, user: User, clients: SocialClients) -> None:
        """카카오·네이버 연결 끊기 (탈퇴 직전). 실패해도 탈퇴는 계속한다 (토큰 만료, 사용자가 먼저 끊음 등)."""
        if user.provider not in ("kakao", "naver") or not user.oauth_refresh_token:
            return
        try:
            await clients.get(user.provider).unlink(user.oauth_refresh_token)
        except (SocialAuthError, KeyError) as exc:
            logger.warning("%s 연결 끊기 실패 (탈퇴는 계속): %s", user.provider, exc)

    def delete_account(self, user: User) -> None:
        """회원 탈퇴 (API 40). 다른 기능의 데이터(찜 등)를 먼저 지우고, 회원 정보와 토큰을 지운다.

        TODO: 일정·공개 코스가 생기면 auth/router.py의 get_auth_service에 지우는 함수를 추가한다 (Q-33).
        """
        for delete_user_data in self.on_account_deleted:
            delete_user_data(user.id)
        self.repo.delete(user.id)

    def _safe_nickname(self, requested: str | None, claims: dict) -> str:
        """소셜 이름·이메일에서 만든 기본 닉네임이 비속어에 걸리면 '산책자1234' 같은 이름으로 바꾼다.
        사용자가 고른 이름이 아니므로 가입을 막지 않는다 (나중에 내 정보에서 바꿀 수 있음)."""
        nickname = _choose_nickname(requested, claims)
        if is_blocked(self.moderator, nickname, "nickname"):
            nickname = f"산책자{secrets.randbelow(10000):04d}"
        return nickname


def consents_from(body: SignupRequest) -> dict[str, bool]:
    return {
        "terms": True,
        "privacy": True,
        "location": body.agree_location,
        "camera": body.agree_camera,
        "photo_training": body.agree_photo_training,
    }


def _choose_nickname(requested: str | None, claims: dict) -> str:
    """닉네임: 보낸 값 → 없으면 소셜 이름(최대 20자) → 그것도 2자 미만이면 이메일 앞부분 → 그것도 없으면 "user" (Q-35)."""
    nickname = requested or (claims.get("name") or "")[:20]
    if len(nickname) < 2:
        nickname = (claims.get("email") or "user").split("@")[0][:20].ljust(2, "_")
    return nickname


# ---------------------------------------------------------------------- 응답 모양으로 바꾸기
def to_user_response(user: User) -> UserResponse:
    return UserResponse(
        id=user.id,
        email=user.email,
        nickname=user.nickname,
        profile_image_url=user.profile_image_url,
        language=user.language,
        provider=user.provider,
        created_at=user.created_at,
    )


def to_consents_response(user: User) -> ConsentsResponse:
    return ConsentsResponse(
        **{name: user.consents.get(name, False) for name in CONSENT_TYPES},
        terms_version=user.terms_version,
        updated_at=user.consents_updated_at,
    )
