"""설명(RAG)의 근거 문단 검색 (repository 층).

DB 테이블 place_paragraph (AI 레포 description/load_paragraphs.py가 채움, 백엔드는 읽기만)
  paragraph_id, place_id, source('script'|'intro'), seq, content_ko, model_version,
  embedding vector(1536, 길이 1), created_at
  UNIQUE(place_id, source, seq, model_version)

검색은 두 가지다. 둘 다 같은 source·model_version의 문단끼리만 비교한다.
- nearest: 한 장소의 문단 중에서 어떤 벡터(칩 태그의 임베딩)와 가장 가까운 k개 (시대·건물·종교 칩)
- closest_pairs: 두 장소의 문단끼리 가장 가까운 짝 k개 (지역 칩, 칩 없음)
- search: 모든 장소의 문단 중에서 어떤 벡터(챗봇 질문의 임베딩)와 가장 가까운 k개 (해치 챗봇, app/chatbot/rag.py)

벡터가 모두 길이 1이라 pgvector의 코사인 "거리" <=> 로 1 - 거리 = 유사도. 비교는 DB(pgvector)가 한다
(axis_vectors.py, 사진 인식 references.py와 같게). paragraph_id는 AI 레포가 문단을 다시 넣을 때마다 바뀌므로
한 번의 설명 요청 안에서만 쓴다.
"""

from dataclasses import dataclass
from typing import Protocol

from sqlalchemy import Engine, text

from app.recognitions.references import to_pgvector


@dataclass(frozen=True)
class Paragraph:
    paragraph_id: int
    place_id: int
    source: str  # script / intro
    seq: int  # 그 장소 안의 순서 (1부터)
    content: str  # 한국어 근거 문장 (place_paragraph.content_ko)
    similarity: float  # 찾을 때 기준(칩 벡터, 상대 장소 문단)과의 코사인 유사도


class Paragraphs(Protocol):
    def nearest(self, place_id: int, vector: list[float], k: int, source: str, model_version: str) -> list[Paragraph]:
        """그 장소의 문단 중 vector와 가장 가까운 k개. 가까운 순. 문단이 없으면 빈 목록."""
        ...

    def closest_pairs(
        self, place_a: int, place_b: int, k: int, source: str, model_version: str
    ) -> list[tuple[Paragraph, Paragraph]]:
        """(A 문단, B 문단) 짝 중 가장 가까운 k개. 가까운 순. 한쪽이라도 문단이 없으면 빈 목록."""
        ...


_NEAREST = text(
    """
    SELECT paragraph_id, place_id, source, seq, content_ko,
           1 - (embedding <=> CAST(:vector AS vector)) AS similarity
    FROM place_paragraph
    WHERE place_id = :place_id AND source = :source AND model_version = :model_version
    ORDER BY embedding <=> CAST(:vector AS vector), paragraph_id
    LIMIT :k
    """
)

_SEARCH = text(
    """
    SELECT paragraph_id, place_id, source, seq, content_ko,
           1 - (embedding <=> CAST(:vector AS vector)) AS similarity
    FROM place_paragraph
    WHERE source = :source AND model_version = :model_version
    ORDER BY embedding <=> CAST(:vector AS vector), paragraph_id
    LIMIT :k
    """
)

# a = A 장소의 문단, b = B 장소의 같은 source·모델 버전 문단
_CLOSEST_PAIRS = text(
    """
    SELECT a.paragraph_id, a.place_id, a.source, a.seq, a.content_ko,
           b.paragraph_id, b.place_id, b.source, b.seq, b.content_ko,
           1 - (a.embedding <=> b.embedding) AS similarity
    FROM place_paragraph a
    JOIN place_paragraph b
      ON b.place_id = :place_b AND b.source = a.source AND b.model_version = a.model_version
    WHERE a.place_id = :place_a AND a.source = :source AND a.model_version = :model_version
    ORDER BY a.embedding <=> b.embedding, a.paragraph_id, b.paragraph_id
    LIMIT :k
    """
)


class PostgresParagraphs:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def nearest(self, place_id: int, vector: list[float], k: int, source: str, model_version: str) -> list[Paragraph]:
        params = {"place_id": place_id, "vector": to_pgvector(vector), "k": k, "source": source, "model_version": model_version}
        with self.engine.connect() as conn:
            return [
                Paragraph(int(pid), int(plc), src, int(seq), content, float(sim))
                for pid, plc, src, seq, content, sim in conn.execute(_NEAREST, params)
            ]

    def search(self, vector: list[float], k: int, source: str, model_version: str) -> list[Paragraph]:
        params = {"vector": to_pgvector(vector), "k": k, "source": source, "model_version": model_version}
        with self.engine.connect() as conn:
            return [
                Paragraph(int(pid), int(plc), src, int(seq), content, float(sim))
                for pid, plc, src, seq, content, sim in conn.execute(_SEARCH, params)
            ]

    def closest_pairs(
        self, place_a: int, place_b: int, k: int, source: str, model_version: str
    ) -> list[tuple[Paragraph, Paragraph]]:
        params = {"place_a": place_a, "place_b": place_b, "k": k, "source": source, "model_version": model_version}
        with self.engine.connect() as conn:
            return [
                (
                    Paragraph(int(a_id), int(a_plc), a_src, int(a_seq), a_content, float(sim)),
                    Paragraph(int(b_id), int(b_plc), b_src, int(b_seq), b_content, float(sim)),
                )
                for a_id, a_plc, a_src, a_seq, a_content, b_id, b_plc, b_src, b_seq, b_content, sim in conn.execute(
                    _CLOSEST_PAIRS, params
                )
            ]


@dataclass(frozen=True)
class ParagraphRow:
    """place_paragraph 한 줄 (테스트·로컬 시험용)"""

    paragraph_id: int
    place_id: int
    source: str
    seq: int
    content: str
    model_version: str
    embedding: list[float]  # 길이 1


def _cosine(x: list[float], y: list[float]) -> float:
    return sum(p * q for p, q in zip(x, y))


class InMemoryParagraphs:
    """테스트·로컬 시험용. DB 없이 같은 계산을 한다 (정렬 기준도 SQL과 같게 유사도 내림차순, 같으면 번호순)."""

    def __init__(self, rows: list[ParagraphRow] | None = None) -> None:
        self.rows = rows or []

    def _rows(self, place_id: int, source: str, model_version: str) -> list[ParagraphRow]:
        return [r for r in self.rows if r.place_id == place_id and r.source == source and r.model_version == model_version]

    @staticmethod
    def _paragraph(row: ParagraphRow, similarity: float) -> Paragraph:
        return Paragraph(row.paragraph_id, row.place_id, row.source, row.seq, row.content, similarity)

    def nearest(self, place_id: int, vector: list[float], k: int, source: str, model_version: str) -> list[Paragraph]:
        scored = [(_cosine(vector, r.embedding), r) for r in self._rows(place_id, source, model_version)]
        scored.sort(key=lambda s: (-s[0], s[1].paragraph_id))
        return [self._paragraph(r, sim) for sim, r in scored[:k]]

    def search(self, vector: list[float], k: int, source: str, model_version: str) -> list[Paragraph]:
        rows = [r for r in self.rows if r.source == source and r.model_version == model_version]
        scored = [(_cosine(vector, r.embedding), r) for r in rows]
        scored.sort(key=lambda s: (-s[0], s[1].paragraph_id))
        return [self._paragraph(r, sim) for sim, r in scored[:k]]

    def closest_pairs(
        self, place_a: int, place_b: int, k: int, source: str, model_version: str
    ) -> list[tuple[Paragraph, Paragraph]]:
        pairs = [
            (_cosine(a.embedding, b.embedding), a, b)
            for a in self._rows(place_a, source, model_version)
            for b in self._rows(place_b, source, model_version)
        ]
        pairs.sort(key=lambda p: (-p[0], p[1].paragraph_id, p[2].paragraph_id))
        return [(self._paragraph(a, sim), self._paragraph(b, sim)) for sim, a, b in pairs[:k]]
