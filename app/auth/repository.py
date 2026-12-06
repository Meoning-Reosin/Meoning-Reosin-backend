"""회원 데이터 읽기·쓰기 (repository 층).

- UserRepository: 메모리. 서버를 다시 켜면 모두 사라진다 (기본, 테스트).
- PostgresUserRepository: DB (users, user_consents, refresh_tokens 테이블). STORAGE=db일 때.
두 클래스는 함수 이름과 결과가 같아서 service와 router는 어느 쪽인지 모른다.

이 층의 규칙: 저장하고 꺼내기만 한다. 가입 조건, 토큰 발급 같은 판단은 service.py가 한다.
"""

import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache

from sqlalchemy import Connection, Engine, text

from app.core.config import get_settings
from app.core.storage import db_engine
from app.core.token_cipher import TokenCipher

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


@dataclass(frozen=True)
class Profile:
    """다른 사람에게 보이는 회원 정보 (공개 코스 작성자 등)."""

    nickname: str
    profile_image_url: str | None


class UserRepository:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._users: dict[int, User] = {}
        self._next_id = 1
        # 리프레시 토큰 jti → (회원 번호, 만료 시각). 여기 없으면 폐기된 토큰이다.
        self._refresh_tokens: dict[str, tuple[int, datetime]] = {}

    def get(self, user_id: int) -> User | None:
        return self._users.get(user_id)

    def profiles(self, user_ids) -> dict[int, Profile]:
        """여러 회원의 닉네임·프로필 사진을 한 번에. 없는 회원은 빠진다."""
        return {
            uid: Profile(user.nickname, user.profile_image_url)
            for uid in set(user_ids)
            if (user := self._users.get(uid)) is not None
        }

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


# ---------------------------------------------------------------- DB 버전

_USER_COLUMNS = """
    user_id, provider, provider_user_id, email, nickname, profile_image_url, language,
    created_at, terms_version, password_hash, oauth_refresh_token
"""
# update()로 바꿀 수 있는 칸. 다른 이름이 오면 오류를 낸다 (오타로 조용히 무시되지 않게).
_UPDATABLE = {"email", "nickname", "profile_image_url", "language", "terms_version", "password_hash", "oauth_refresh_token"}


class PostgresUserRepository:
    """users + user_consents + refresh_tokens.

    - 동의는 user_consents에 항목마다 한 줄. consents_updated_at은 그 줄들의 가장 늦은 updated_at.
    - oauth_refresh_token은 암호화해서 저장하고, 꺼낼 때 푼다 (TokenCipher).
    - 리프레시 토큰을 폐기하면 줄을 지우지 않고 revoked_at을 채운다 (언제 끊겼는지 남김).
    - 회원을 지우면 동의·토큰·찜 등은 DB 규칙(ON DELETE CASCADE)으로 같이 지워진다.
    """

    def __init__(self, engine: Engine, cipher: TokenCipher) -> None:
        self.engine = engine
        self.cipher = cipher

    # --- 읽기 ---
    def _load(self, conn: Connection, where: str, params: dict) -> User | None:
        row = conn.execute(text(f"SELECT {_USER_COLUMNS} FROM users WHERE {where}"), params).mappings().first()
        if row is None:
            return None
        consent_rows = conn.execute(
            text("SELECT consent_type, agreed, updated_at FROM user_consents WHERE user_id = :id"), {"id": row["user_id"]}
        ).all()
        return User(
            id=row["user_id"],
            provider=row["provider"],
            provider_user_id=row["provider_user_id"],
            email=row["email"],
            nickname=row["nickname"],
            profile_image_url=row["profile_image_url"],
            language=row["language"],
            created_at=row["created_at"],
            consents={c.consent_type: c.agreed for c in consent_rows},
            terms_version=row["terms_version"],
            consents_updated_at=max((c.updated_at for c in consent_rows), default=None),
            password_hash=row["password_hash"],
            oauth_refresh_token=self.cipher.decrypt(row["oauth_refresh_token"]),
        )

    def get(self, user_id: int) -> User | None:
        with self.engine.connect() as conn:
            return self._load(conn, "user_id = :id", {"id": user_id})

    def profiles(self, user_ids) -> dict[int, Profile]:
        """여러 회원의 닉네임·프로필 사진을 한 번에 (목록에서 회원마다 따로 묻지 않게). 없는 회원은 빠진다."""
        ids = sorted(set(user_ids))
        if not ids:
            return {}
        with self.engine.connect() as conn:
            rows = conn.execute(
                text("SELECT user_id, nickname, profile_image_url FROM users WHERE user_id = ANY(:ids)"), {"ids": ids}
            )
            return {uid: Profile(nickname, image) for uid, nickname, image in rows}

    def get_by_provider(self, provider: str, provider_user_id: str) -> User | None:
        with self.engine.connect() as conn:
            return self._load(conn, "provider = :p AND provider_user_id = :pid", {"p": provider, "pid": provider_user_id})

    def get_by_email(self, email: str) -> User | None:
        """이메일이 같은 회원 (대소문자 무시). DB의 lower(email) UNIQUE 인덱스를 탄다."""
        with self.engine.connect() as conn:
            return self._load(conn, "lower(email) = lower(:email)", {"email": email.strip()})

    # --- 쓰기 ---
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
        """가입. 같은 (provider, provider_user_id)가 이미 있으면 그 회원을 돌려준다 (메모리 버전과 같음)."""
        with self.engine.begin() as conn:
            user_id = conn.execute(
                text(
                    """
                    INSERT INTO users (provider, provider_user_id, email, nickname, profile_image_url, language,
                                       terms_version, password_hash, oauth_refresh_token)
                    VALUES (:provider, :pid, :email, :nickname, :picture, :language, :terms, :pw, :oauth)
                    ON CONFLICT (provider, provider_user_id) DO NOTHING
                    RETURNING user_id
                    """
                ),
                {
                    "provider": provider,
                    "pid": provider_user_id,
                    "email": email,
                    "nickname": nickname,
                    "picture": profile_image_url,
                    "language": language,
                    "terms": terms_version,
                    "pw": password_hash,
                    "oauth": self.cipher.encrypt(oauth_refresh_token),
                },
            ).scalar()
            if user_id is not None:
                self._upsert_consents(conn, user_id, consents)
                return self._load(conn, "user_id = :id", {"id": user_id})
            return self._load(conn, "provider = :p AND provider_user_id = :pid", {"p": provider, "pid": provider_user_id})

    def update(self, user_id: int, **changes) -> User | None:
        unknown = set(changes) - _UPDATABLE
        if unknown:
            raise ValueError(f"바꿀 수 없는 칸: {sorted(unknown)}")
        with self.engine.begin() as conn:
            if changes:
                params = dict(changes, id=user_id)
                if "oauth_refresh_token" in params:
                    params["oauth_refresh_token"] = self.cipher.encrypt(params["oauth_refresh_token"])
                sets = ", ".join(f"{key} = :{key}" for key in changes)
                conn.execute(text(f"UPDATE users SET {sets}, updated_at = now() WHERE user_id = :id"), params)
            return self._load(conn, "user_id = :id", {"id": user_id})

    def update_consents(self, user_id: int, changes: dict[str, bool]) -> User | None:
        with self.engine.begin() as conn:
            if conn.execute(text("SELECT 1 FROM users WHERE user_id = :id"), {"id": user_id}).first() is None:
                return None
            self._upsert_consents(conn, user_id, changes)
            return self._load(conn, "user_id = :id", {"id": user_id})

    @staticmethod
    def _upsert_consents(conn: Connection, user_id: int, consents: dict[str, bool]) -> None:
        for consent_type, agreed in consents.items():
            conn.execute(
                text(
                    """
                    INSERT INTO user_consents (user_id, consent_type, agreed) VALUES (:id, :type, :agreed)
                    ON CONFLICT (user_id, consent_type) DO UPDATE SET agreed = EXCLUDED.agreed, updated_at = now()
                    """
                ),
                {"id": user_id, "type": consent_type, "agreed": agreed},
            )

    def delete(self, user_id: int) -> None:
        with self.engine.begin() as conn:
            conn.execute(text("DELETE FROM users WHERE user_id = :id"), {"id": user_id})

    # --- 리프레시 토큰 ---
    def save_refresh_token(self, jti: str, user_id: int, expires_at: datetime) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO refresh_tokens (jti, user_id, expires_at) VALUES (:jti, :id, :exp) ON CONFLICT (jti) DO NOTHING"
                ),
                {"jti": jti, "id": user_id, "exp": expires_at},
            )

    def is_refresh_token_active(self, jti: str, user_id: int) -> bool:
        with self.engine.connect() as conn:
            row = conn.execute(
                text(
                    """
                    SELECT 1 FROM refresh_tokens
                    WHERE jti = :jti AND user_id = :id AND revoked_at IS NULL AND expires_at > now()
                    """
                ),
                {"jti": jti, "id": user_id},
            ).first()
            return row is not None

    def revoke_refresh_token(self, jti: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text("UPDATE refresh_tokens SET revoked_at = now() WHERE jti = :jti AND revoked_at IS NULL"), {"jti": jti}
            )

    def revoke_all_refresh_tokens(self, user_id: int) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text("UPDATE refresh_tokens SET revoked_at = now() WHERE user_id = :id AND revoked_at IS NULL"),
                {"id": user_id},
            )


_repository = UserRepository()


@lru_cache
def _postgres_repository(engine: Engine) -> PostgresUserRepository:
    return PostgresUserRepository(engine, TokenCipher(get_settings().oauth_token_key))


def get_user_repository() -> UserRepository | PostgresUserRepository:
    """서버 전체가 함께 쓰는 저장소 하나. STORAGE=db면 DB, 아니면 메모리.

    테스트에서는 dependency_overrides로 새것을 끼운다.
    """
    engine = db_engine()
    return _postgres_repository(engine) if engine is not None else _repository
