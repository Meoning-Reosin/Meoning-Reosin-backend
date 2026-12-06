"""시연용 데모 데이터(회원·찜·일정·코스 담기)를 DB에 넣는다.

- 데모 회원은 terms_version = 'demo' 로 표시한다. 다시 실행하면 데모 회원의 찜·일정·담기 기록을 지우고 새로 만든다.
- 정리: DELETE FROM users WHERE terms_version = 'demo';  (하위 데이터는 CASCADE로 함께 삭제)

사용: DATABASE_URL(postgresql://...), DEMO_PASSWORD 환경변수를 설정한 뒤
    PYTHONPATH=. python scripts/seed_demo_data.py --dry-run   (끝에서 취소, 시험만)
    PYTHONPATH=. python scripts/seed_demo_data.py             (저장)
"""

import argparse
import os
import random
import itertools
from datetime import date, timedelta

import psycopg

from app.auth.passwords import hash_password, is_valid_password

USER_COUNT = 30
CONSENTS = {"terms": True, "privacy": True, "location": True, "camera": True, "photo_training": False}

ADJECTIVES = ["느긋한", "부지런한", "호기심 많은", "조용한", "씩씩한", "다정한", "여유로운", "활기찬", "차분한", "엉뚱한", "꼼꼼한", "상냥한"]
NOUNS = ["다람쥐", "고양이", "수달", "너구리", "참새", "거북이", "토끼", "고래", "펭귄", "여우", "사슴", "오리"]


def make_title(rng, places, names):
    first, last = names[places[0]], names[places[-1]]
    candidates = [
        f"{first}에서 {last}까지",
        f"{first}부터 시작하는 {len(places)}곳 산책",
        f"{first} 포함 {len(places)}곳 걷기",
    ]
    ok = [t for t in candidates if len(t) <= 50]
    return rng.choice(ok) if ok else f"{first} 산책"[:50]

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    url = os.environ["DATABASE_URL"]
    password = os.environ["DEMO_PASSWORD"]
    if not is_valid_password(password):
        raise SystemExit("비밀번호는 8~64자, 영문과 숫자를 모두 넣어야 합니다.")
    password_hash = hash_password(password)
    rng = random.Random(7)

    with psycopg.connect(url) as conn, conn.cursor() as cur:
        cur.execute("SELECT place_id, name_ko FROM places ORDER BY place_id")
        rows = cur.fetchall()
        place_ids = [r[0] for r in rows]
        place_names = {r[0]: r[1] for r in rows}
        cur.execute("SELECT course_id FROM courses ORDER BY course_id")
        course_ids = [row[0] for row in cur.fetchall()]
        if len(place_ids) < 6:
            raise SystemExit("장소가 부족합니다. 장소 시드를 먼저 실행하세요.")

        cur.execute("SELECT user_id FROM users WHERE terms_version = 'demo'")
        old_ids = [row[0] for row in cur.fetchall()]
        if old_ids:
            cur.execute("DELETE FROM course_adds WHERE user_id = ANY(%s)", (old_ids,))
            cur.execute("DELETE FROM course_bookmarks WHERE user_id = ANY(%s)", (old_ids,))
            cur.execute("DELETE FROM itineraries WHERE owner_id = ANY(%s)", (old_ids,))

        # user_ids = []
        # for i in range(1, USER_COUNT + 1):
        user_ids = []
        nicknames = [f"{a} {n}" for a, n in rng.sample(list(itertools.product(ADJECTIVES, NOUNS)), k=USER_COUNT)]
        for i in range(1, USER_COUNT + 1):
            email = f"demo{i:02d}@example.com"
            cur.execute(
                """
                INSERT INTO users (provider, provider_user_id, email, password_hash, nickname, language, terms_version)
                VALUES ('email', %s, %s, %s, %s, 'ko', 'demo')
                ON CONFLICT (provider, provider_user_id) DO UPDATE
                    SET nickname = EXCLUDED.nickname, password_hash = EXCLUDED.password_hash, updated_at = now()
                RETURNING user_id
                """,
                (email, email, password_hash, nicknames[i - 1]),
            )
            user_id = cur.fetchone()[0]
            user_ids.append(user_id)
            for consent_type, agreed in CONSENTS.items():
                cur.execute(
                    "INSERT INTO user_consents (user_id, consent_type, agreed) VALUES (%s, %s, %s) "
                    "ON CONFLICT (user_id, consent_type) DO NOTHING",
                    (user_id, consent_type, agreed),
                )
            cur.execute(
                "INSERT INTO notification_settings (user_id) VALUES (%s) ON CONFLICT (user_id) DO NOTHING",
                (user_id,),
            )
            for place_id in rng.sample(place_ids, k=min(len(place_ids), rng.randint(3, 8))):
                cur.execute(
                    "INSERT INTO bookmarks (user_id, place_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (user_id, place_id),
                )

        public_itineraries = []
        for i, user_id in enumerate(user_ids, start=1):
            for n in range(1, rng.randint(1, 3) + 1):
                places = rng.sample(place_ids, k=rng.randint(3, min(6, len(place_ids))))
                title = make_title(rng, places, place_names)
                is_public = n == 1 or rng.random() < 0.5
                start = date.today() + timedelta(days=rng.randint(0, 30))
                cur.execute(
                    """
                    INSERT INTO itineraries (owner_id, title, travel_date, is_public, published_at, thumbnail_place_id)
                    VALUES (%s, %s, %s, %s, CASE WHEN %s THEN now() END, %s)
                    RETURNING itinerary_id
                    """,
                    (user_id, title, start, is_public, is_public, places[0]),
                )
                itinerary_id = cur.fetchone()[0]
                for order, place_id in enumerate(places, start=1):
                    cur.execute(
                        "INSERT INTO itinerary_items (itinerary_id, place_id, visit_order) VALUES (%s, %s, %s)",
                        (itinerary_id, place_id, order),
                    )
                if is_public:
                    public_itineraries.append((itinerary_id, user_id))

        for user_id in user_ids:
            others = [it for it in public_itineraries if it[1] != user_id]
            for itinerary_id, _ in rng.sample(others, k=min(len(others), rng.randint(1, 3))):
                cur.execute(
                    "INSERT INTO course_bookmarks (user_id, itinerary_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (user_id, itinerary_id),
                )
                cur.execute(
                    "INSERT INTO course_adds (course_type, course_id, user_id) VALUES ('public', %s, %s) "
                    "ON CONFLICT ON CONSTRAINT uq_course_adds_user DO NOTHING",
                    (itinerary_id, user_id),
                )
            for course_id in rng.sample(course_ids, k=min(len(course_ids), rng.randint(0, 2))):
                cur.execute(
                    "INSERT INTO course_adds (course_type, course_id, user_id) VALUES ('curated', %s, %s) "
                    "ON CONFLICT ON CONSTRAINT uq_course_adds_user DO NOTHING",
                    (course_id, user_id),
                )

        if args.dry_run:
            conn.rollback()
            print("dry-run: 모두 취소했습니다.")
        else:
            conn.commit()
            print(f"완료: 데모 회원 {len(user_ids)}명, 공개 일정 {len(public_itineraries)}개")


if __name__ == "__main__":
    main()