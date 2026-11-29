"""해치 챗봇 (BOT-01, 명세서 39·59번). 미결 사항 Q-24, Q-44의 1차 안:
정해 둔 질문 + 키워드 연결 + 기능 바로가기. AI가 자유롭게 답하는 대화는 확장안(BOT-02, Azure OpenAI)이다.

답 고르는 순서
1. question_id를 보냈으면(질문 버튼) 그 질문.
2. 글자에서 질문 키워드를 찾아 가장 많이 맞는 질문. 같으면 앞 번호.
3. 질문은 못 찾았지만 장소 이름이 들어 있으면 그 장소 소개 (키워드 연결). 예: "딜쿠샤 알려줘"
4. 다 아니면 기본 안내 (is_fallback=true).

질문 중 dynamic이 있는 것은 장소 카드를 붙인다.
- nearby: 기준 위치(lat·lng → 글에 나온 장소 → 장소 화면의 place_id)에서 가까운 3곳
- next: 기준 장소(글에 나온 장소 → place_id)와 카테고리가 많이 겹치고 가까운 3곳

대화는 저장하지 않는다 (Q-24). 자유 대화가 생기면 history를 함께 보낸다.
"""

import json
import re
from functools import lru_cache
from pathlib import Path

from app.chatbot import schemas
from app.core.errors import AppError
from app.core.geo import distance_m, walk_minutes
from app.places import errors as _place_errors  # noqa: F401  PLACE_NOT_FOUND, INVALID_LOCATION 등록
from app.places.repository import Place, PlaceRepository, pick

DATA_FILE = Path(__file__).parent / "data" / "questions.json"
CARD_COUNT = 3
PLANNING_SOURCE = {"ko": "워크크 기획팀", "en": "Walk Creator Crew planning team"}


@lru_cache
def load_questions(path: Path = DATA_FILE) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text).lower()


class ChatbotService:
    def __init__(self, places: PlaceRepository, data: dict | None = None) -> None:
        self.places = places
        self.data = data or load_questions()
        self.by_id = {q["id"]: q for q in self.data["questions"]}

    # ------------------------------------------------------------------ 59. 질문 버튼
    def questions(self, *, lang: str) -> schemas.QuestionListResponse:
        return schemas.QuestionListResponse(
            greeting=pick(self.data["greeting"], lang),
            items=[schemas.QuestionItem(question_id=q["id"], text=pick(q["text"], lang)) for q in self.data["questions"]],
        )

    # ------------------------------------------------------------------ 39. 질문하기
    def ask(self, body: schemas.ChatRequest, *, lang: str) -> schemas.ChatResponse:
        if (body.lat is None) != (body.lng is None):
            raise AppError("INVALID_LOCATION")
        here = self.places.get_place(body.place_id) if body.place_id is not None else None
        if body.place_id is not None and here is None:
            raise AppError("PLACE_NOT_FOUND")

        mentioned = self._mentioned_place(body.message)
        question = self.by_id.get(body.question_id) if body.question_id is not None else self._match(body.message)

        if question:
            return self._answer(question, lang=lang, base=mentioned or here, lat=body.lat, lng=body.lng)
        if mentioned:
            return self._introduce(mentioned, lang)
        return schemas.ChatResponse(
            answer=pick(self.data["fallback"], lang),
            references=[],
            related_places=[],
            action=None,
            matched_question_id=None,
            is_fallback=True,
        )

    # ------------------------------------------------------------------ 고르기
    def _match(self, message: str) -> dict | None:
        text = _norm(message)
        best, best_hits = None, 0
        for q in self.data["questions"]:
            hits = sum(1 for keyword in q["keywords"] if _norm(keyword) in text)
            if hits > best_hits:
                best, best_hits = q, hits
        return best

    def _mentioned_place(self, message: str) -> Place | None:
        """글에 들어 있는 장소 이름 (한국어·영어). 여럿이면 긴 이름이 먼저 (예: '구 러시아공사관 터')."""
        text = _norm(message)
        names = sorted(
            ((_norm(name), p) for p in self.places.list_places() for name in p.name.values()),
            key=lambda pair: -len(pair[0]),
        )
        return next((p for name, p in names if len(name) >= 2 and name in text), None)

    # ------------------------------------------------------------------ 답 만들기
    def _answer(self, q: dict, *, lang: str, base: Place | None, lat: float | None, lng: float | None) -> schemas.ChatResponse:
        cards: list[schemas.RelatedPlace] = []
        action = schemas.Action(label=pick(q["action"]["label"], lang), path=q["action"]["path"])
        dynamic = q.get("dynamic")
        if dynamic == "nearby":
            origin = (lat, lng) if lat is not None else ((base.lat, base.lng) if base else None)
            if origin:
                cards = self._nearest(origin, lang, exclude=base.id if base and lat is None else None)
        elif dynamic == "next" and base:
            cards = self._next_from(base, lang)
            action = schemas.Action(label=pick({"ko": "관련 이야기 계속보기", "en": "More related stories"}, lang), path=f"/places/{base.id}/related")
        return schemas.ChatResponse(
            answer=pick(q["answer"], lang),
            references=[],
            related_places=cards,
            action=action,
            matched_question_id=q["id"],
            is_fallback=False,
        )

    def _introduce(self, place: Place, lang: str) -> schemas.ChatResponse:
        name = pick(place.name, lang)
        summary = pick(place.summary, lang)
        answer = f"{name}: {summary}" if lang == "en" else f"{name}에 대해 아뢰옵니다. {summary}"
        return schemas.ChatResponse(
            answer=answer,
            references=[
                schemas.Reference(
                    place_id=place.id,
                    title=f"{name} introduction" if lang == "en" else f"{name} 소개",
                    source=pick(PLANNING_SOURCE, lang),
                    paragraph_id=None,
                )
            ],
            related_places=[self._card(place, lang, None)],
            action=schemas.Action(label=pick({"ko": "장소 자세히 보기", "en": "View this place"}, lang), path=f"/places/{place.id}"),
            matched_question_id=None,
            is_fallback=False,
        )

    def _nearest(self, origin: tuple[float, float], lang: str, exclude: int | None) -> list[schemas.RelatedPlace]:
        rows = sorted(
            ((distance_m(origin[0], origin[1], p.lat, p.lng), p) for p in self.places.list_places() if p.id != exclude),
            key=lambda r: (r[0], r[1].id),
        )
        return [self._card(p, lang, d) for d, p in rows[:CARD_COUNT]]

    def _next_from(self, base: Place, lang: str) -> list[schemas.RelatedPlace]:
        rows = []
        for p in self.places.list_places():
            if p.id == base.id:
                continue
            shared = len(set(p.category_ids) & set(base.category_ids))
            rows.append((-shared, distance_m(base.lat, base.lng, p.lat, p.lng), p))
        rows.sort(key=lambda r: (r[0], r[1], r[2].id))
        return [self._card(p, lang, d) for _, d, p in rows[:CARD_COUNT]]

    def _card(self, place: Place, lang: str, dist: int | None) -> schemas.RelatedPlace:
        return schemas.RelatedPlace(
            place_id=place.id,
            name=pick(place.name, lang),
            name_en=pick(place.name, "en"),
            thumbnail_url=place.thumbnail_url,
            distance_m=dist,
            walk_minutes=walk_minutes(dist) if dist is not None else None,
        )
