"""일정 대화 실시간 연결 (API 60, Q-38).

역할 나누기
- 메시지 저장·조회는 REST(API 51·52)가 한다. 이 파일은 "새 메시지가 왔다"고 알려 주기만 한다.
- 화면이 열려 있는 동안 WebSocket으로 연결해 두면, 누가 52번으로 메시지를 보내는 순간 같은 일정에 연결된 모두에게
  {"type": "message", "message": {...51번 한 줄과 같은 모양}} 을 보낸다.
- 끊기면 프론트가 다시 연결하고, 놓친 메시지는 51번(after)으로 받는다. 그래서 여기서 놓쳐도 데이터는 안전하다.

⚠️ 연결 목록을 서버 메모리에 둔다. 서버(프로세스)가 여러 개면 서로의 연결을 모르므로 MVP는 서버 1대로 운영한다.
   서버를 늘리면 Redis pub/sub 같은 중계기를 MessageHub 뒤에 붙인다 (broadcast만 바꾸면 됨).
"""

import asyncio
from collections import defaultdict
from collections.abc import Callable

from fastapi import WebSocket


class MessageHub:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        # 일정 번호 → {연결: (회원 번호, 언어)}
        self._rooms: dict[int, dict[WebSocket, tuple[int, str]]] = defaultdict(dict)

    async def join(self, itinerary_id: int, websocket: WebSocket, user_id: int, lang: str) -> None:
        async with self._lock:
            self._rooms[itinerary_id][websocket] = (user_id, lang)

    async def leave(self, itinerary_id: int, websocket: WebSocket) -> None:
        async with self._lock:
            room = self._rooms.get(itinerary_id)
            if room is not None:
                room.pop(websocket, None)
                if not room:
                    self._rooms.pop(itinerary_id, None)

    def user_ids(self, itinerary_id: int) -> set[int]:
        """지금 이 일정 대화 화면을 열어 둔 회원들 (이 사람들에게는 알림을 따로 남기지 않는다)."""
        return {user_id for user_id, _ in self._rooms.get(itinerary_id, {}).values()}

    def count(self, itinerary_id: int) -> int:
        return len(self._rooms.get(itinerary_id, {}))

    async def broadcast(self, itinerary_id: int, build: Callable[[int, str], dict | None]) -> None:
        """연결된 사람마다 build(회원 번호, 언어)로 보낼 내용을 만든다 (is_mine·탈퇴자 표시 언어가 사람마다 다름).

        build가 None을 돌려주면 그 사람은 더 이상 볼 수 없는 것(나갔거나 일정이 지워짐)이라 연결을 닫는다.
        보내다 실패한 연결(이미 끊김)은 목록에서 뺀다.
        """
        async with self._lock:
            targets = list(self._rooms.get(itinerary_id, {}).items())
        for websocket, (user_id, lang) in targets:
            payload = build(user_id, lang)
            try:
                if payload is None:
                    await websocket.close(code=CLOSE_FORBIDDEN)
                    await self.leave(itinerary_id, websocket)
                else:
                    await websocket.send_json(payload)
            except Exception:  # noqa: BLE001  끊긴 연결은 조용히 정리
                await self.leave(itinerary_id, websocket)


# 프론트가 닫힌 이유를 알 수 있게 쓰는 닫기 코드 (4000번대는 앱이 정해 쓰는 번호)
CLOSE_UNAUTHENTICATED = 4401  # 로그인 필요 → 프론트는 토큰을 새로 받고 다시 연결
CLOSE_FORBIDDEN = 4403  # 이 일정을 볼 수 없음 → 다시 연결하지 않음
CLOSE_NOT_FOUND = 4404  # 없는 일정 → 다시 연결하지 않음
CLOSE_BAD_ORIGIN = 1008  # 허용하지 않은 사이트에서 연결 (다른 사이트가 로그인 쿠키로 몰래 연결하는 것 막기)

_hub = MessageHub()


def get_message_hub() -> MessageHub:
    """서버 전체가 함께 쓰는 연결 목록. 테스트에서는 dependency_overrides로 새것을 끼운다."""
    return _hub
