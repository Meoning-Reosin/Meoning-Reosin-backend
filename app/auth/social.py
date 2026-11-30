"""카카오·네이버 로그인 (OAuth 2.0 인가 코드 방식, 서버 리디렉션). Google은 google.py.

흐름 (둘 다 같음)
1. build_authorization_url(state): 로그인·동의 화면 주소
2. exchange_code(code, state): 콜백으로 받은 code → 액세스·리프레시 토큰
3. fetch_profile(access_token): 사용자 고유번호, 닉네임, 프로필 사진, 이메일(있으면)
4. unlink(refresh_token): 탈퇴할 때 우리 앱과의 연결 끊기 (다음에 다시 동의 화면이 뜸)

회원은 이메일이 아니라 각 서비스의 사용자 고유번호(id)로 구분한다.
- 카카오: 비즈 앱이 아니면 이메일을 주지 않는다. 그래서 이메일 없이도 가입된다.
- 네이버: 개발 중 상태에서는 개발자와 "멤버관리"에 등록한 아이디만 로그인된다. 이메일은 사용자가 정한 연락처 이메일.

탈퇴 때 연결을 끊으려면 그 사용자의 토큰이 필요하다. 가입할 때 받은 리프레시 토큰을 저장해 두고,
탈퇴할 때 새 액세스 토큰을 받아 연결 끊기를 부른다 (카카오 리프레시 토큰 2달, 네이버 1년).
연결 끊기에 실패해도 우리 서비스 탈퇴는 그대로 진행한다.
"""

from dataclasses import dataclass
from typing import Annotated, Literal, Protocol
from urllib.parse import urlencode

import httpx
from fastapi import Depends

from app.core.config import Settings, get_settings

Provider = Literal["kakao", "naver"]
PROVIDER_NAMES = {"google": "Google", "kakao": "카카오", "naver": "네이버", "email": "이메일"}


# 테스트에서 httpx.MockTransport를 끼워 진짜 카카오·네이버를 부르지 않게 한다
_transport: httpx.AsyncBaseTransport | None = None


class SocialAuthError(Exception):
    """카카오·네이버와 통신하다 실패했거나 응답이 이상할 때."""


@dataclass
class SocialProfile:
    provider: str
    id: str
    email: str | None
    name: str
    picture: str | None
    refresh_token: str | None  # 탈퇴 때 연결 끊기용


@dataclass
class SocialTokens:
    access_token: str
    refresh_token: str | None


class SocialOAuthClient(Protocol):
    provider: str

    def build_authorization_url(self, state: str) -> str: ...

    async def exchange_code(self, code: str, state: str) -> SocialTokens: ...

    async def fetch_profile(self, tokens: SocialTokens) -> SocialProfile: ...

    async def unlink(self, refresh_token: str) -> None: ...


async def _post(url: str, *, data: dict | None = None, headers: dict | None = None) -> dict:
    try:
        async with httpx.AsyncClient(timeout=10, transport=_transport) as client:
            response = await client.post(url, data=data, headers=headers)
    except httpx.HTTPError as exc:
        raise SocialAuthError(f"request failed: {type(exc).__name__}") from exc
    return _json(response)


async def _get(url: str, *, params: dict | None = None, headers: dict | None = None) -> dict:
    try:
        async with httpx.AsyncClient(timeout=10, transport=_transport) as client:
            response = await client.get(url, params=params, headers=headers)
    except httpx.HTTPError as exc:
        raise SocialAuthError(f"request failed: {type(exc).__name__}") from exc
    return _json(response)


def _json(response: httpx.Response) -> dict:
    try:
        body = response.json()
    except ValueError as exc:
        raise SocialAuthError(f"not json ({response.status_code})") from exc
    if response.status_code != 200 or not isinstance(body, dict) or body.get("error"):
        # 오류 설명에 토큰이 들어 있지 않으므로 코드만 남긴다
        code = body.get("error") if isinstance(body, dict) else None
        raise SocialAuthError(f"{response.status_code} {code or ''}".strip())
    return body


# ---------------------------------------------------------------------- 카카오
class KakaoOAuthClient:
    """https://developers.kakao.com/docs/latest/ko/kakaologin/rest-api"""

    provider = "kakao"
    AUTHORIZE = "https://kauth.kakao.com/oauth/authorize"
    TOKEN = "https://kauth.kakao.com/oauth/token"
    ME = "https://kapi.kakao.com/v2/user/me"
    UNLINK = "https://kapi.kakao.com/v1/user/unlink"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def build_authorization_url(self, state: str) -> str:
        params = {
            "client_id": self.settings.kakao_client_id,
            "redirect_uri": self.settings.kakao_redirect_uri,
            "response_type": "code",
            "state": state,
        }
        return f"{self.AUTHORIZE}?{urlencode(params)}"

    def _client_params(self) -> dict:
        params = {"client_id": self.settings.kakao_client_id}
        if self.settings.kakao_client_secret:  # 클라이언트 시크릿을 "사용함"으로 켰으면 꼭 보내야 한다
            params["client_secret"] = self.settings.kakao_client_secret
        return params

    async def exchange_code(self, code: str, state: str) -> SocialTokens:
        body = await _post(
            self.TOKEN,
            data={
                "grant_type": "authorization_code",
                "redirect_uri": self.settings.kakao_redirect_uri,
                "code": code,
                **self._client_params(),
            },
        )
        if not body.get("access_token"):
            raise SocialAuthError("no access_token")
        return SocialTokens(body["access_token"], body.get("refresh_token"))

    async def fetch_profile(self, tokens: SocialTokens) -> SocialProfile:
        body = await _get(self.ME, headers={"Authorization": f"Bearer {tokens.access_token}"})
        if not body.get("id"):
            raise SocialAuthError("no id")
        account = body.get("kakao_account") or {}
        profile = account.get("profile") or {}
        # 이메일은 동의했고, 쓸 수 있고(is_email_valid), 인증된(is_email_verified) 것만 받는다
        email = account.get("email") if account.get("is_email_valid") and account.get("is_email_verified") else None
        picture = None if profile.get("is_default_image") else profile.get("profile_image_url")
        return SocialProfile(
            provider=self.provider,
            id=str(body["id"]),
            email=email,
            name=profile.get("nickname") or "",
            picture=picture,
            refresh_token=tokens.refresh_token,
        )

    async def unlink(self, refresh_token: str) -> None:
        body = await _post(
            self.TOKEN, data={"grant_type": "refresh_token", "refresh_token": refresh_token, **self._client_params()}
        )
        await _post(self.UNLINK, headers={"Authorization": f"Bearer {body['access_token']}"})


# ---------------------------------------------------------------------- 네이버
class NaverOAuthClient:
    """https://developers.naver.com/docs/login/api/api.md"""

    provider = "naver"
    AUTHORIZE = "https://nid.naver.com/oauth2.0/authorize"
    TOKEN = "https://nid.naver.com/oauth2.0/token"
    ME = "https://openapi.naver.com/v1/nid/me"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def build_authorization_url(self, state: str) -> str:
        params = {
            "client_id": self.settings.naver_client_id,
            "redirect_uri": self.settings.naver_redirect_uri,
            "response_type": "code",
            "state": state,
        }
        return f"{self.AUTHORIZE}?{urlencode(params)}"

    def _client_params(self) -> dict:
        return {"client_id": self.settings.naver_client_id, "client_secret": self.settings.naver_client_secret}

    async def exchange_code(self, code: str, state: str) -> SocialTokens:
        body = await _post(
            self.TOKEN, data={"grant_type": "authorization_code", "code": code, "state": state, **self._client_params()}
        )
        if not body.get("access_token"):
            raise SocialAuthError("no access_token")
        return SocialTokens(body["access_token"], body.get("refresh_token"))

    async def fetch_profile(self, tokens: SocialTokens) -> SocialProfile:
        body = await _get(self.ME, headers={"Authorization": f"Bearer {tokens.access_token}"})
        if body.get("resultcode") != "00" or not (body.get("response") or {}).get("id"):
            raise SocialAuthError(f"resultcode {body.get('resultcode')}")
        me = body["response"]
        return SocialProfile(
            provider=self.provider,
            id=str(me["id"]),
            email=me.get("email") or None,
            name=me.get("nickname") or me.get("name") or "",
            picture=me.get("profile_image") or None,
            refresh_token=tokens.refresh_token,
        )

    async def unlink(self, refresh_token: str) -> None:
        body = await _post(
            self.TOKEN, data={"grant_type": "refresh_token", "refresh_token": refresh_token, **self._client_params()}
        )
        await _post(
            self.TOKEN,
            data={
                "grant_type": "delete",
                "access_token": body["access_token"],
                "service_provider": "NAVER",
                **self._client_params(),
            },
        )


class SocialClients:
    """공급자 이름 → 클라이언트. 테스트에서는 get_social_clients를 가짜로 바꿔 끼운다."""

    def __init__(self, clients: dict[str, SocialOAuthClient]) -> None:
        self.clients = clients

    def get(self, provider: str) -> SocialOAuthClient:
        return self.clients[provider]


def get_social_clients(settings: Annotated[Settings, Depends(get_settings)]) -> SocialClients:
    return SocialClients({"kakao": KakaoOAuthClient(settings), "naver": NaverOAuthClient(settings)})
