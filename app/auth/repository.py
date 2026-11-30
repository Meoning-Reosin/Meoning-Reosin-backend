"""회원 데이터 읽기·쓰기 (repository 층, 임시: 메모리).

DB가 준비되기 전까지 회원, 동의 기록, 리프레시 토큰을 메모리에 둔다.
서버를 다시 켜면 모두 사라진다. DB를 붙일 때는 이 파일의 UserRepository를 DB 버전으로 바꾸면 되고,
service와 router는 그대로 둔다 (users, user_consents, refresh_tokens 테이블).

이 층의 규칙: 저장하고 꺼내기만 한다. 가입 조건, 토큰 발급 같은 판단은 service.py가 한다.
"""

import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime

CONSENT_TYPES = ("terms", "privacy", "location", "camera", "photo_training")


@dataclass
class User:
    id: int  # 우리 서비스의 회원 번호
    provider: str  # 가입 경로: "google" / "kakao" / "naver" / "email"
    # 그 서비스의 사용자 고유번호 (Google sub, 카카오·네이버 id). 이메일 가입은 이메일(소문자).
    # 소셜 로그인은 이메일 대신 이 값으로 회원을 찾는다 (이메일은 바뀌거나 없을 수 있어서).
    provider_user_id: str
    email: str | None  # 카카오는 비즈 앱이 아니면 이메일을 주지 않아 비어 있을 수 있다
    nickname: str  # 2~20자, 중복 허용
    profile_image_url: str | None  # 처음엔 소셜 프로필 사진
    language: str  # "ko" 또는 "en"
    created_at: datetime
    consents: dict[str, bool] = field(default_factory=dict)  # CONSENT_TYPES별 동의 여부
    terms_version: str | None = None  # 동의한 약관 버전
    consents_updated_at: datetime | None = None
    password_hash: str | None = None  # 이메일 가입만 (argon2id). 원래 비밀번호는 저장하지 않는다
    # 카카오·네이버 리프레시 토큰: 탈퇴할 때 연결 끊기에 쓴다. DB로 옮길 때는 암호화해서 저장한다
    oauth_refresh_token: str | None = None


class UserRepository:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._users: dict[int, User] = {}
        self._next_id = 1
        # 리프레시 토큰 jti → (회원 번호, 만료 시각). 여기 없으면 폐기된 토큰이다.
        self._refresh_tokens: dict[str, tuple[int, datetime]] = {}

    def get(self, user_id: int) -> User | None:
        return self._users.get(user_id)

    def get_by_provider(self, provider: str, provider_user_id: str) -> User | None:
        for user in self._users.values():
            if user.provider == provider and user.provider_user_id == provider_user_id:
                return user
        return None

    def get_by_email(self, email: str) -> User | None:
        """이메일이 같은 회원 (대소문자 무시). 가입 경로와 상관없이 찾는다."""
        email = email.strip().lower()
        for user in self._users.values():
            if user.email and user.email.lower() == email:
                return user
        return None

    def create(
        self,
        *,
        provider: str,
        provider_user_id: str,
        email: str | None,
        nickname: str,
        profile_image_url: str | None,
        language: str,
        consents: dict[str, bool],
        terms_version: str,
        password_hash: str | None = None,
        oauth_refresh_token: str | None = None,
    ) -> User:
        with self._lock:
            existing = self.get_by_provider(provider, provider_user_id)
            if existing:
                return existing
            now = datetime.now(UTC)
            user = User(
                id=self._next_id,
                provider=provider,
                provider_user_id=provider_user_id,
                email=email,
                nickname=nickname,
                profile_image_url=profile_image_url,
                language=language,
                created_at=now,
                consents=consents,
                terms_version=terms_version,
                consents_updated_at=now,
                password_hash=password_hash,
                oauth_refresh_token=oauth_refresh_token,
            )
            self._users[user.id] = user
            self._next_id += 1
            return user

    def update(self, user_id: int, **changes) -> User | None:
        with self._lock:
            user = self._users.get(user_id)
            if user is None:
                return None
            for key, value in changes.items():
                setattr(user, key, value)
            return user

    def update_consents(self, user_id: int, changes: dict[str, bool]) -> User | None:
        with self._lock:
            user = self._users.get(user_id)
            if user is None:
                return None
            user.consents = {**user.consents, **changes}
            user.consents_updated_at = datetime.now(UTC)
            return user

    def delete(self, user_id: int) -> None:
        """회원과 그 회원의 리프레시 토큰을 지운다.

        TODO: 일정, 찜, 공개 코스가 생기면 함께 지운다 (Q-33).
        """
        with self._lock:
            self._users.pop(user_id, None)
            for jti in [j for j, (uid, _) in self._refresh_tokens.items() if uid == user_id]:
                del self._refresh_tokens[jti]

    # --- 리프레시 토큰 ---
    def save_refresh_token(self, jti: str, user_id: int, expires_at: datetime) -> None:
        with self._lock:
            self._refresh_tokens[jti] = (user_id, expires_at)

    def is_refresh_token_active(self, jti: str, user_id: int) -> bool:
        record = self._refresh_tokens.get(jti)
        return record is not None and record[0] == user_id and record[1] > datetime.now(UTC)

    def revoke_refresh_token(self, jti: str) -> None:
        with self._lock:
            self._refresh_tokens.pop(jti, None)

    def revoke_all_refresh_tokens(self, user_id: int) -> None:
        """비밀번호를 바꾸면 다른 기기의 로그인도 모두 끊는다."""
        with self._lock:
            for jti in [j for j, (uid, _) in self._refresh_tokens.items() if uid == user_id]:
                del self._refresh_tokens[jti]


_repository = UserRepository()


def get_user_repository() -> UserRepository:
    """서버 전체가 함께 쓰는 저장소 하나. 테스트에서는 dependency_overrides로 새것을 끼운다."""
    return _repository
