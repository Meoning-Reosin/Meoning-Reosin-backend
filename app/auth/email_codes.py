"""이메일 인증 코드와 로그인 실패 횟수 (repository 층, 임시: 메모리).

인증 코드
- 6자리 숫자, 10분 동안 쓸 수 있다. 원래 숫자는 저장하지 않고 해시만 둔다.
- 한 코드에 5번 틀리면 그 코드는 버린다 (다시 받아야 함).
- 같은 이메일로는 60초에 한 번, 1시간에 5번까지 보낸다 (메일 폭탄·발송 한도 보호).
- 용도(purpose)마다 따로: "signup"(가입), "reset"(비밀번호 재설정)

로그인 실패
- 같은 이메일로 5번 틀리면 10분 동안 로그인을 막는다. 성공하거나 비밀번호를 재설정하면 초기화.

서버가 여러 대가 되거나 다시 켜지면 사라진다. 나중에 Redis(또는 DB)로 옮긴다.
"""

import hashlib
import hmac
import secrets
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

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


_repository = EmailCodeRepository()


def get_email_code_repository() -> EmailCodeRepository:
    return _repository
