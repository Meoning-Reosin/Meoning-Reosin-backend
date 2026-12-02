"""이메일 인증 코드와 로그인 실패 횟수 (repository 층).

- EmailCodeRepository: 전부 메모리 (기본, 테스트).
- PostgresEmailCodeRepository: 인증 코드와 발송 제한은 DB(email_codes 테이블), 로그인 실패 잠금은 메모리.
  STORAGE=db일 때. 서버가 여러 대여도 코드를 받은 서버와 확인하는 서버가 달라도 된다.
  로그인 잠금은 서버를 다시 켜면 풀려도 괜찮은 보안 장치라 메모리에 둔다 (팀 결정 12/2).

인증 코드
- 6자리 숫자, 10분 동안 쓸 수 있다. 원래 숫자는 저장하지 않고 해시만 둔다.
- 한 코드에 5번 틀리면 그 코드는 버린다 (다시 받아야 함).
- 같은 이메일로는 60초에 한 번, 1시간에 5번까지 보낸다 (메일 폭탄·발송 한도 보호).
- 용도(purpose)마다 따로: "signup"(가입), "reset"(비밀번호 재설정)

로그인 실패
- 같은 이메일로 5번 틀리면 10분 동안 로그인을 막는다. 성공하거나 비밀번호를 재설정하면 초기화.

메모리 버전은 서버가 여러 대가 되거나 다시 켜지면 사라진다.
1시간 5번은 메모리 버전이 "최근 1시간 안의 발송 수", DB 버전이 "첫 발송부터 1시간 동안의 발송 수"로 센다
(DB에 발송 시각 목록 대신 send_count, window_started_at 두 칸만 두기로 해서). 둘 다 한 시간에 5번을 넘지 못한다.
"""

import hashlib
import hmac
import secrets
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import lru_cache

from sqlalchemy import Connection, Engine, text

from app.core.storage import db_engine

CODE_MINUTES = 10
MAX_ATTEMPTS = 5
RESEND_SECONDS = 60
MAX_SENDS_PER_HOUR = 5
LOGIN_MAX_FAILURES = 5
LOGIN_LOCK_MINUTES = 10


def _now() -> datetime:
    return datetime.now(UTC)


def _digest(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


@dataclass
class _Code:
    digest: str
    expires_at: datetime
    attempts: int = 0


@dataclass
class _Sends:
    last_sent: datetime | None = None
    history: list[datetime] = field(default_factory=list)


class SendLimited(Exception):
    """너무 자주 보냄. retry_after: 몇 초 뒤에 다시 보낼 수 있는지"""

    def __init__(self, retry_after: int) -> None:
        super().__init__(retry_after)
        self.retry_after = retry_after


class EmailCodeRepository:
    def __init__(self, now=_now) -> None:
        self._lock = threading.Lock()
        self._codes: dict[tuple[str, str], _Code] = {}
        self._sends: dict[tuple[str, str], _Sends] = {}
        self._failures: dict[str, list[datetime]] = {}
        self._locked_until: dict[str, datetime] = {}
        self.now = now  # 테스트에서 시간을 바꿔 끼운다

    # --- 인증 코드 ---
    def issue(self, purpose: str, email: str) -> str:
        """새 코드를 만들고 돌려준다 (메일 보내기는 호출한 쪽). 너무 자주 보내면 SendLimited."""
        key = (purpose, email)
        now = self.now()
        with self._lock:
            sends = self._sends.setdefault(key, _Sends())
            sends.history = [t for t in sends.history if now - t < timedelta(hours=1)]
            if sends.last_sent and (now - sends.last_sent).total_seconds() < RESEND_SECONDS:
                raise SendLimited(RESEND_SECONDS - int((now - sends.last_sent).total_seconds()))
            if len(sends.history) >= MAX_SENDS_PER_HOUR:
                raise SendLimited(int((sends.history[0] + timedelta(hours=1) - now).total_seconds()) + 1)
            code = f"{secrets.randbelow(1_000_000):06d}"
            self._codes[key] = _Code(_digest(code), now + timedelta(minutes=CODE_MINUTES))
            sends.last_sent = now
            sends.history.append(now)
            return code

    def cancel_last_send(self, purpose: str, email: str) -> None:
        """메일 보내기가 실패했을 때: 코드를 버리고 다시 보낼 수 있게 한다."""
        key = (purpose, email)
        with self._lock:
            self._codes.pop(key, None)
            sends = self._sends.get(key)
            if sends and sends.history:
                sends.history.pop()
                sends.last_sent = sends.history[-1] if sends.history else None

    def check(self, purpose: str, email: str, code: str) -> bool:
        """맞으면 True이고 코드는 써 버린다. 틀리면 횟수를 센다. 만료·5번 틀림이면 코드를 버린다."""
        key = (purpose, email)
        with self._lock:
            saved = self._codes.get(key)
            if saved is None:
                return False
            if saved.expires_at <= self.now() or saved.attempts >= MAX_ATTEMPTS:
                self._codes.pop(key, None)
                return False
            if hmac.compare_digest(saved.digest, _digest(code.strip())):
                self._codes.pop(key, None)
                return True
            saved.attempts += 1
            if saved.attempts >= MAX_ATTEMPTS:
                self._codes.pop(key, None)
            return False

    # --- 로그인 실패 ---
    def locked_seconds(self, email: str) -> int:
        until = self._locked_until.get(email)
        if until is None:
            return 0
        left = (until - self.now()).total_seconds()
        if left <= 0:
            with self._lock:
                self._locked_until.pop(email, None)
            return 0
        return int(left) + 1

    def record_failure(self, email: str) -> None:
        now = self.now()
        with self._lock:
            recent = [t for t in self._failures.get(email, []) if now - t < timedelta(minutes=LOGIN_LOCK_MINUTES)]
            recent.append(now)
            if len(recent) >= LOGIN_MAX_FAILURES:
                self._locked_until[email] = now + timedelta(minutes=LOGIN_LOCK_MINUTES)
                recent = []
            self._failures[email] = recent

    def clear_failures(self, email: str) -> None:
        with self._lock:
            self._failures.pop(email, None)
            self._locked_until.pop(email, None)


# ---------------------------------------------------------------- DB 버전

# 코드를 써 버렸거나 버렸을 때 code_hash에 넣는 값 (칸이 NOT NULL이라 빈 글자로 "코드 없음"을 나타낸다)
_NO_CODE = ""
# 메일 보내기가 실패해서 발송을 취소했을 때 sent_at에 넣는 값: 60초를 기다리지 않고 바로 다시 보낼 수 있게
_LONG_AGO = datetime(1970, 1, 1, tzinfo=UTC)


class PostgresEmailCodeRepository:
    """email_codes (email, purpose) 한 줄에 지금 코드와 발송 기록을 같이 둔다.

    code_hash, attempts, expires_at: 지금 코드 (써 버리면 code_hash = '')
    sent_at: 마지막 발송 (60초 제한), send_count + window_started_at: 1시간 5번 제한
    같은 이메일로 동시에 요청이 와도 줄을 잠그고(SELECT ... FOR UPDATE) 처리해서 숫자가 어긋나지 않는다.
    시각은 DB의 now()가 아니라 이 클래스의 now()를 쓴다 (메모리 버전과 같게, 테스트에서 시간을 바꿀 수 있게).
    """

    def __init__(self, engine: Engine, now=_now) -> None:
        self.engine = engine
        self.now = now
        self._logins = EmailCodeRepository(now=lambda: self.now())  # 로그인 실패 잠금은 메모리

    @staticmethod
    def _lock_row(conn: Connection, purpose: str, email: str):
        return (
            conn.execute(
                text(
                    """
                    SELECT code_hash, attempts, expires_at, sent_at, send_count, window_started_at
                    FROM email_codes WHERE email = :email AND purpose = :purpose
                    FOR UPDATE
                    """
                ),
                {"email": email, "purpose": purpose},
            )
            .mappings()
            .first()
        )

    @staticmethod
    def _clear_code(conn: Connection, purpose: str, email: str) -> None:
        conn.execute(
            text("UPDATE email_codes SET code_hash = :none, attempts = 0 WHERE email = :email AND purpose = :purpose"),
            {"none": _NO_CODE, "email": email, "purpose": purpose},
        )

    # --- 인증 코드 ---
    def issue(self, purpose: str, email: str) -> str:
        now = self.now()
        code = f"{secrets.randbelow(1_000_000):06d}"
        params = {"email": email, "purpose": purpose, "hash": _digest(code), "expires": now + timedelta(minutes=CODE_MINUTES), "now": now}
        with self.engine.begin() as conn:
            row = self._lock_row(conn, purpose, email)
            if row is None:
                # 처음 보내는 이메일. 동시에 같은 줄을 만들려고 하면 하나만 들어가고, 나머지는 줄을 잠그고 다시 본다.
                inserted = conn.execute(
                    text(
                        """
                        INSERT INTO email_codes (email, purpose, code_hash, attempts, expires_at, sent_at, send_count, window_started_at)
                        VALUES (:email, :purpose, :hash, 0, :expires, :now, 1, :now)
                        ON CONFLICT (email, purpose) DO NOTHING
                        RETURNING email
                        """
                    ),
                    params,
                ).first()
                if inserted is not None:
                    return code
                row = self._lock_row(conn, purpose, email)

            waited = (now - row["sent_at"]).total_seconds()
            if waited < RESEND_SECONDS:
                raise SendLimited(RESEND_SECONDS - int(waited))
            window_start, count = row["window_started_at"], row["send_count"]
            if now - window_start >= timedelta(hours=1):
                window_start, count = now, 0
            if count >= MAX_SENDS_PER_HOUR:
                raise SendLimited(int((window_start + timedelta(hours=1) - now).total_seconds()) + 1)
            conn.execute(
                text(
                    """
                    UPDATE email_codes
                    SET code_hash = :hash, attempts = 0, expires_at = :expires, sent_at = :now,
                        send_count = :count, window_started_at = :window
                    WHERE email = :email AND purpose = :purpose
                    """
                ),
                dict(params, count=count + 1, window=window_start),
            )
            return code

    def cancel_last_send(self, purpose: str, email: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    UPDATE email_codes
                    SET code_hash = :none, attempts = 0, sent_at = :long_ago, send_count = GREATEST(send_count - 1, 0)
                    WHERE email = :email AND purpose = :purpose
                    """
                ),
                {"none": _NO_CODE, "long_ago": _LONG_AGO, "email": email, "purpose": purpose},
            )

    def check(self, purpose: str, email: str, code: str) -> bool:
        with self.engine.begin() as conn:
            row = self._lock_row(conn, purpose, email)
            if row is None or row["code_hash"] == _NO_CODE:
                return False
            if row["expires_at"] <= self.now() or row["attempts"] >= MAX_ATTEMPTS:
                self._clear_code(conn, purpose, email)
                return False
            if hmac.compare_digest(row["code_hash"], _digest(code.strip())):
                self._clear_code(conn, purpose, email)
                return True
            attempts = row["attempts"] + 1
            if attempts >= MAX_ATTEMPTS:
                self._clear_code(conn, purpose, email)
            else:
                conn.execute(
                    text("UPDATE email_codes SET attempts = :a WHERE email = :email AND purpose = :purpose"),
                    {"a": attempts, "email": email, "purpose": purpose},
                )
            return False

    # --- 로그인 실패 (메모리) ---
    def locked_seconds(self, email: str) -> int:
        return self._logins.locked_seconds(email)

    def record_failure(self, email: str) -> None:
        self._logins.record_failure(email)

    def clear_failures(self, email: str) -> None:
        self._logins.clear_failures(email)


_repository = EmailCodeRepository()


@lru_cache
def _postgres_repository(engine: Engine) -> PostgresEmailCodeRepository:
    return PostgresEmailCodeRepository(engine)


def get_email_code_repository() -> EmailCodeRepository | PostgresEmailCodeRepository:
    """서버 전체가 함께 쓰는 저장소 하나. STORAGE=db면 코드는 DB, 아니면 전부 메모리."""
    engine = db_engine()
    return _postgres_repository(engine) if engine is not None else _repository
