"""다음 장소 추천(18)과 두 장소의 연결 설명(19)의 업무 규칙 (service 층).

추천 흐름 (AI 파트 결정 11/29):
1. 지금 장소에서 반경(RADIUS_M) 안의 장소만 후보로 남긴다. 지금 장소는 뺀다.
2. 남은 시간(remaining_minutes)을 보내면 도보 + 관람 시간이 그 안에 드는 곳만 남긴다.
   시대·건물·종교 칩이면 그 축으로 추천할 수 없는 곳(scorer.has_axis = False, 태그가 빈 축)도 뺀다.
3. 누른 칩(chip_axis·chip_tag, 예전 방식은 category_id)에 따라 정렬한다.
   - 칩 없음(전체): 겹치는 카테고리 비율 70% + 가까움 30%
   - 시대·건물·종교 칩: 축 점수 × 연결 유사도 (scorer.py)
   - 지역 칩(정동·시청, 종로, 서대문): 가까운 순 (지역 이름표와 상관없이)
4. 반경 안 후보가 MIN_RESULTS보다 적으면 반경 밖에서 가까운 곳으로 채운다.

화면 위 칩(filters, 12/2 AI 파트와 합의):
- 지금 장소의 AI 태그(place_axis_tags.tags)를 축마다 CHIP_TAGS_PER_AXIS개까지 + 지금 장소의 지역 카테고리 칩
- AI 태그가 없으면(로컬 개발, 태그 생성 전) 지금 장소의 카테고리로 칩을 만든다 (예전과 같은 칩)
- 같은 축의 태그는 추천 목록이 같다 (정렬은 축으로만). 태그는 어떤 칩이 눌렸는지 표시하고, API 19 설명에 쓰인다.

연결 설명(19)은 두 가지다.
- explainer가 있으면(Azure OpenAI·DB 설정이 있을 때) RAG로 만든다 (explainer.py). 만들지 못하면 다음 장소 대본의 첫 문장으로 대체(is_fallback).
- explainer가 없으면(로컬 개발, 테스트) 예전 템플릿 문장이다. 같이 가진 카테고리가 없으면 대본 첫 문장으로 대체.
응답 모양은 둘 다 같다.
"""

import re

from app.core.errors import AppError
from app.core.geo import distance_m, walk_minutes
from app.places import errors as _place_errors  # noqa: F401  PLACE_NOT_FOUND 등록
from app.places.congestion import CongestionService
from app.places.repository import Place, PlaceRepository, pick
from app.places.service import PlaceService
from app.recommendations import config
from app.recommendations import errors as _errors  # noqa: F401  오류 코드 등록
from app.recommendations import schemas
from app.recommendations.axis_vectors import ChipTag
from app.recommendations.explainer import REGION, Chip, Explainer, make_chip
from app.recommendations.scorer import AXES, AxisScorer

OVERALL_SHARE_WEIGHT = 0.7  # 전체 보기: 겹치는 카테고리 비율의 비중 (나머지는 가까움)


class RecommendationService:
    def __init__(
        self,
        repo: PlaceRepository,
        places: PlaceService,
        scorer: AxisScorer,
        radius_m: int = config.RADIUS_M,
        min_results: int = config.MIN_RESULTS,
        congestion: CongestionService | None = None,  # 카드의 혼잡도 (없으면 null)
        explainer: Explainer | None = None,  # 연결 설명 RAG (없으면 템플릿 문장)
    ) -> None:
        self.repo = repo
        self.places = places
        self.scorer = scorer
        self.congestion = congestion
        self.explainer = explainer
        self.radius_m = radius_m
        self.min_results = min_results

    # ------------------------------------------------------------------
    # 18. 다음 장소 추천
    # ------------------------------------------------------------------
    def recommend(
        self,
        place_id: int,
        *,
        lang: str,
        user_id: int | None,
        category_id: int | None = None,
        chip_axis: str | None = None,
        chip_tag: str | None = None,
        remaining_minutes: int | None = None,
        lat: float | None = None,
        lng: float | None = None,
        size: int = 10,
    ) -> schemas.RecommendationResponse:
        base = self._get_place(place_id)
        if (lat is None) != (lng is None):
            raise AppError("INVALID_LOCATION")
        origin = (lat, lng) if lat is not None else (base.lat, base.lng)

        chip = make_chip(chip_axis, chip_tag)  # 잘못된 조합이면 INVALID_CHIP
        axis: str | None = None
        if chip is not None:  # 새 방식. chip_axis가 있으면 category_id는 보지 않는다
            category_id = None
            axis = None if chip.axis == REGION else chip.axis
            basis = "distance" if chip.axis == REGION else "axis"
        elif category_id is not None:  # 예전 방식 (프론트가 바뀔 때까지)
            category = self.repo.get_category(category_id)
            if category is None:
                raise AppError("CATEGORY_NOT_FOUND")
            axis = category.axis
            basis = "axis" if axis else "distance"
        else:
            basis = "overall"

        # 1·2. 후보 고르기: (장소, 지금 장소에서의 거리, 출발 위치에서의 거리)
        candidates = []
        for p in self.repo.list_places():
            if p.id == base.id:
                continue
            if axis is not None and not self.scorer.has_axis(p, axis):  # 그 축 태그가 없는 곳 (0점으로 보여 주지 않음)
                continue
            from_origin = distance_m(origin[0], origin[1], p.lat, p.lng)
            if remaining_minutes is not None and walk_minutes(from_origin) + p.expected_visit_minutes > remaining_minutes:
                continue
            candidates.append((p, distance_m(base.lat, base.lng, p.lat, p.lng), from_origin))

        inside = [c for c in candidates if c[1] <= self.radius_m]
        outside = sorted((c for c in candidates if c[1] > self.radius_m), key=lambda c: c[1])
        filled = outside[: max(0, self.min_results - len(inside))]

        # 3. 점수 매기고 정렬. 반경 안 장소를 먼저, 채운 장소는 뒤에
        def ranked(group):
            scored = [(self._relevance(base, p, d_base, basis, axis), d_base, p, d_origin) for p, d_base, d_origin in group]
            scored.sort(key=lambda s: (-s[0], s[1], s[2].id))
            return scored

        ordered = [(s, True) for s in ranked(inside)] + [(s, False) for s in ranked(filled)]
        cards = {c.place_id: c for c in self.places.place_cards([s[2].id for s, _ in ordered], lang=lang, user_id=user_id)}

        shown = ordered[:size]
        if self.congestion:
            self.congestion.prefetch([s[2] for s, _ in shown])
        items = []
        for (relevance, _d_base, p, d_origin), within in shown:
            card = cards[p.id]
            matched = self._shared_category_names(base, p, lang)
            walk = walk_minutes(d_origin)
            items.append(
                schemas.RecommendationItem(
                    place_id=p.id,
                    name=card.name,
                    name_en=card.name_en,
                    area=card.area,
                    thumbnail_url=card.thumbnail_url,
                    lat=p.lat,
                    lng=p.lng,
                    relevance=round(relevance, 2),
                    distance_m=d_origin,
                    walk_minutes=walk,
                    expected_visit_minutes=p.expected_visit_minutes,
                    is_open_now=self.places.is_open_now(p),
                    congestion=self._crowd(p),
                    matched_categories=matched,
                    relation_summary=_summary_line(matched, walk, lang),
                    categories=card.categories,
                    bookmark_count=card.bookmark_count,
                    is_bookmarked=card.is_bookmarked,
                    within_radius=within,
                )
            )

        return schemas.RecommendationResponse(
            base_place=self._brief(base, lang),
            filters=self._filters(base, lang),
            chip_axis=chip.axis if chip else None,
            chip_tag=chip.tag if chip else None,
            category_id=category_id,
            basis=basis,
            radius_m=self.radius_m,
            items=items,
        )

    def _filters(self, base: Place, lang: str) -> list[schemas.Filter]:
        """화면 위 칩. AI 태그 칩(시대 → 건물 → 종교 순) 다음에 지역 칩. AI 태그가 없으면 카테고리 칩."""
        categories = [c for cid in base.category_ids if (c := self.repo.get_category(cid)) is not None]
        region = [
            schemas.Filter(axis=REGION, tag=None, name=pick(c.name, lang), category_id=c.id)
            for c in categories
            if c.axis is None
        ]
        tags = self.scorer.chip_tags(base)
        if tags is None:  # 카테고리 칩: 시대·건물·종교 카테고리는 카테고리 이름(한국어)을 태그로 쓴다
            return [
                schemas.Filter(axis=c.axis, tag=pick(c.name, "ko"), name=pick(c.name, lang), category_id=c.id)
                if c.axis
                else schemas.Filter(axis=REGION, tag=None, name=pick(c.name, lang), category_id=c.id)
                for c in categories
            ]
        chips = [
            # tag는 한국어 그대로(눌렀을 때 돌아오는 값), name만 화면 언어. 겹침 제거·개수 제한은 한국어 태그 기준이라 두 언어 칩이 같다
            schemas.Filter(axis=axis, tag=t.ko, name=t.en if lang == "en" else t.ko, category_id=None)
            for axis in AXES
            for t in _unique_by_ko(tags.get(axis, []))[: config.CHIP_TAGS_PER_AXIS]
        ]
        return chips + region

    def _relevance(self, base: Place, other: Place, d_base: int, basis: str, axis: str | None) -> float:
        closeness = max(0.0, 1 - d_base / (2 * self.radius_m))  # 반경의 두 배에서 0
        if basis == "overall":
            share = len(set(base.category_ids) & set(other.category_ids)) / max(1, len(base.category_ids))
            return OVERALL_SHARE_WEIGHT * share + (1 - OVERALL_SHARE_WEIGHT) * closeness
        if axis is None:  # 지역 칩: 가까운 순
            return closeness
        return self.scorer.axis_score(other, axis) * self.scorer.link_similarity(base, other, axis)

    # ------------------------------------------------------------------
    # 19. 두 장소의 연결 설명
    # ------------------------------------------------------------------
    def relation(
        self, place_id: int, target_place_id: int, *, lang: str, chip: Chip | None = None
    ) -> schemas.RelationResponse:
        """chip: 사용자가 추천 카드를 누를 때 선택돼 있던 칩. 없으면 None (전체)"""
        if place_id == target_place_id:
            raise AppError("SAME_PLACE")
        a = self._get_place(place_id)
        b = self._get_place(target_place_id)
        d = distance_m(a.lat, a.lng, b.lat, b.lng)
        walk = walk_minutes(d)
        shared = self._shared_category_names(a, b, lang)

        explained = (
            self.explainer.explain(a.id, pick(a.name, lang), b.id, pick(b.name, lang), lang=lang, chip=chip)
            if self.explainer
            else None
        )
        if explained is not None:  # RAG 설명 (검증 통과)
            topic = explained.topic or (shared[0] if shared else _RELATED_TOPIC[lang])
            explanation = explained.text
            references = explained.references
            is_fallback = False
        elif shared and self.explainer is None:  # 설명기가 없을 때만 쓰는 예전 템플릿
            topic = shared[0]
            explanation = _explain(pick(a.name, lang), pick(a.summary, lang), pick(b.name, lang), pick(b.summary, lang), shared, walk, lang)
            references = [
                schemas.Reference(title=_ref_title(pick(p.name, lang), lang), source=_PLANNING_SOURCE[lang], paragraph_id=None)
                for p in (a, b)
            ]
            is_fallback = False
        else:
            # 같이 가진 카테고리가 없거나 RAG 설명을 만들지 못하면 기본 설명: 다음 장소 대본의 첫 문장 (명세서 19번)
            script = b.scripts.get(lang) or b.scripts.get("ko")
            topic = _NEARBY_TOPIC[lang]
            explanation = _first_sentence(script.content) if script else pick(b.summary, lang)
            references = [schemas.Reference(title=_script_title(pick(b.name, lang), lang), source="odii", paragraph_id=None)]
            is_fallback = True

        return schemas.RelationResponse(
            from_place=self._brief(a, lang),
            to_place=self._brief(b, lang),
            topic=topic,
            explanation=explanation,
            references=references,
            visit_info=schemas.VisitInfo(
                walk_minutes=walk, distance_m=d, is_open_now=self.places.is_open_now(b), congestion=self._crowd(b)
            ),
            is_fallback=is_fallback,
        )

    # ------------------------------------------------------------------
    # 공통 도우미
    # ------------------------------------------------------------------
    def _get_place(self, place_id: int) -> Place:
        place = self.repo.get_place(place_id)
        if place is None:
            raise AppError("PLACE_NOT_FOUND")
        return place

    def _crowd(self, place: Place) -> str | None:
        """혼잡도 한 단어 (여유/보통/약간 붐빔/붐빔). 서울시 데이터를 못 받으면 None."""
        return self.congestion.level(place) if self.congestion else None

    def _brief(self, place: Place, lang: str) -> schemas.PlaceBrief:
        return schemas.PlaceBrief(
            place_id=place.id, name=pick(place.name, lang), name_en=pick(place.name, "en"), thumbnail_url=place.thumbnail_url
        )

    def _shared_category_names(self, a: Place, b: Place, lang: str) -> list[str]:
        """a의 카테고리 순서대로, b도 가진 카테고리 이름."""
        shared = [cid for cid in a.category_ids if cid in b.category_ids]
        return [pick(c.name, lang) for cid in shared if (c := self.repo.get_category(cid)) is not None]


# --- 문장 템플릿 (언어별) ---
_PLANNING_SOURCE = {"ko": "워크크 기획팀", "en": "Walk Creator Crew planning team"}
_NEARBY_TOPIC = {"ko": "가까운 장소", "en": "Nearby place"}
_RELATED_TOPIC = {"ko": "이어지는 이야기", "en": "Connected story"}  # RAG 설명인데 칩도, 같은 카테고리도 없을 때


def _unique_by_ko(tags: list[ChipTag]) -> list[ChipTag]:
    """같은 한국어 태그가 여러 번이면 처음 것만 (순서 유지)."""
    seen: dict[str, ChipTag] = {}
    for t in tags:
        seen.setdefault(t.ko, t)
    return list(seen.values())


def _summary_line(matched: list[str], walk: int, lang: str) -> str:
    if lang == "en":
        if matched:
            return f"Linked through {', '.join(matched)}"
        return f"A {walk} min walk away"
    if matched:
        return f"{' · '.join(matched)} 이야기로 이어지는 곳"
    return f"걸어서 {walk}분 거리에 있는 곳"


def _explain(a_name: str, a_summary: str, b_name: str, b_summary: str, shared: list[str], walk: int, lang: str) -> str:
    if lang == "en":
        return (
            f"Both places are tied to {', '.join(shared)}.\n\n"
            f"{a_name}: {a_summary}\n{b_name}: {b_summary}\n\n"
            f"It is about a {walk} min walk from {a_name} to {b_name}."
        )
    return (
        f"두 장소 모두 '{' · '.join(shared)}' 이야기와 이어져 있어요.\n\n"
        f"{a_name} — {a_summary}\n{b_name} — {b_summary}\n\n"
        f"{a_name}에서 {b_name}까지 걸어서 약 {walk}분이에요."
    )


def _ref_title(name: str, lang: str) -> str:
    return f"{name} introduction" if lang == "en" else f"{name} 소개"


def _script_title(name: str, lang: str) -> str:
    return f"{name} narration" if lang == "en" else f"{name} 해설 대본"


def _first_sentence(text: str) -> str:
    """대본의 첫 문장. 앞에 붙은 [임시 대본] 같은 표시는 뺀다."""
    text = re.sub(r"^\s*\[[^\]]*\]\s*", "", text)
    parts = re.split(r"(?<=[.!?。])\s+", text.strip(), maxsplit=1)
    return parts[0]
