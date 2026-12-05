# 워크크(Walk Creator Crew) 백엔드

서울의 역사 장소를 사진으로 찾고, 해설을 듣고, 걸을 코스를 짜는 서비스 워크크의 FastAPI 백엔드입니다.
화면은 프론트 저장소 [Meoning-Reosin-frontend](https://github.com/Meoning-Reosin/Meoning-Reosin-frontend)에 있습니다.

- 배포: Azure Container Apps (`main`에 머지하면 GitHub Actions가 자동 배포)
- API 문서: 서버를 켜고 `/docs` (HTTP API 76개 + 일정 대화 WebSocket 1개)

---

## 1. 무엇을 하나요

| 기능 | 하는 일 | 주요 주소 (`/api/v1` 생략) |
| --- | --- | --- |
| 회원 | Google·카카오·네이버·이메일 로그인, 내 정보, 프로필 사진, 탈퇴 | `/auth/*`, `/users/me` |
| 사진 인식 | 찍은 사진과 위치로 어느 장소인지 찾기 (Azure AI Vision + 참조 사진 벡터) | `POST /recognitions` |
| 관광지 | 장소 목록·상세, 운영 정보, 실시간 혼잡도, 해설 대본, 카테고리 | `/places`, `/categories` |
| 추천 | 다음 장소 추천(시대·건물·종교·지역 칩), 두 장소 연결 설명(Azure OpenAI RAG) | `/places/{id}/recommendations`, `/relations/{id}` |
| 길 찾기 | 현재 위치 → 장소, 장소 여러 곳 걷는 길 (TMAP 보행자 경로), 네이버 지도 링크 | `/places/{id}/directions`, `/routes/walk` |
| 코스 | 추천 코스(운영), 공개 코스(회원), 둘을 합친 전체 코스 목록, 맞춤코스(내 찜으로) | `/courses`, `/public-courses`, `/course-feed`, `/custom-courses` |
| 찜 | 장소 찜, 공개 코스 찜 | `/bookmarks`, `/public-courses/{id}/bookmark` |
| 여행 일정 | 일정 만들기, 장소·코스 담기, 순서·메모·방문 체크, 종료일·달력, 대표 사진, 공개 | `/itineraries` |
| 함께하기 | 초대 링크, 함께하는 사람, 일정 대화 (화면에서는 숨김) | `/invites`, `/itineraries/{id}/messages` |
| 알림 | 알림 목록·읽음, 알림 설정 | `/notifications` |
| 해치 챗봇 | 장소 정보 질문에 답하기 (Azure OpenAI RAG, 없으면 정해 둔 답) | `/chat` |
| 행사 | 서울 문화행사 소식 | `/events` |

### 화면마다 숫자가 같게
- **도보 시간·거리**는 모든 화면(일정, 추천·공개 코스, 전체 코스 목록, 맞춤코스, 지도)이 같은 TMAP 값을 씁니다 (`app/directions/legs.py`). 못 받으면 직선거리 × 1.3 어림값이고, 응답에 `source`(`tmap`/`estimate`)로 표시합니다.
- 걷기 20분 이상인 구간은 `transit_recommended=true`와 네이버 지도 대중교통 길찾기 링크(`transit_links`)를 줍니다.
- **담긴 수**(`itinerary_count`)는 코스를 일정에 담은 회원 수입니다 (한 사람은 1번).

---

## 2. 구조

```
app/
  main.py          앱 시작점: 오류 처리, CORS, 라우터 등록
  core/            설정(config), DB 연결, 보안(JWT), 공통 오류, 거리 계산
  external/        외부 API 연결: TMAP, TourAPI, 서울 열린데이터, 오디
  auth/            회원·로그인·프로필 사진 (Blob 또는 서버 폴더)
  places/          관광지·카테고리·추천 코스·혼잡도·운영 정보
  recognitions/    사진 인식
  recommendations/ 다음 장소 추천, 연결 설명 (RAG)
  directions/      길 찾기, 장소 사이 도보 구간(legs), 지도 링크
  course_feed/     전체 코스 목록 (추천 + 공개)
  custom_courses/  맞춤코스 (지금은 임시 규칙: 찜 + 근처 1~2곳, AI 연결 예정)
  public_courses/  공개 코스, 찜, 따라 걷기
  itineraries/     여행 일정, 함께하는 사람, 대표 사진, 담긴 수
  invites/ messages/ notifications/ bookmarks/ chatbot/ events/ moderation/ media/ languages/
alembic/versions/  DB 변경 기록 (0001 ~ 0006)
scripts/           seed_reference_data.py(장소 데이터 넣기), fill_congestion_area.py(혼잡도 지역 채우기)
tests/             pytest (기능별 폴더, tests/db는 DB 저장소 시험)
```

기능 폴더는 모두 같은 3층입니다.

| 층 | 파일 | 하는 일 |
| --- | --- | --- |
| router | `router.py` | 주소, 요청·응답 모양, 로그인 확인 |
| service | `service.py` | 업무 규칙 (권한, 중복, 계산). HTTP를 모름 |
| repository | `repository.py` | 저장하고 꺼내기. 메모리 버전과 DB 버전이 함수 이름·결과가 같음 |

**저장 위치** (`STORAGE`): `memory`(기본, 서버를 다시 켜면 사라짐) / `db`(PostgreSQL). 배포 서버는 `db`입니다.
장소·카테고리·추천 코스는 서버가 켜질 때 한 번 읽습니다 (DB에 장소를 넣으면 서버를 다시 시작해야 반영).

---

## 3. 로컬 실행

### 준비물

| 필요한 것 | 확인 명령 | 설치 (macOS) |
| --- | --- | --- |
| Git | `git --version` | `brew install git` |
| Python **3.12** | `python3.12 --version` | `brew install python@3.12` |
| `.env` 파일 | — | 강현에게 개인 메시지로 받기 (단톡방이나 깃에 올리지 않기) |
| Docker (선택) | `docker --version` | DB 저장소 시험을 돌릴 때만 |

Windows는 [python.org](https://www.python.org/downloads/)에서 3.12를 설치합니다. 두 저장소를 한 폴더 아래 나란히 두는 것을 권장합니다 (`~/wcc/backend`, `~/wcc/frontend`).

### 설치

```bash
mkdir -p ~/wcc && cd ~/wcc
git clone https://github.com/Meoning-Reosin/Meoning-Reosin-backend.git backend
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Windows(PowerShell)는 `source .venv/bin/activate` 대신 `.venv\Scripts\Activate.ps1`을 실행합니다.

### `.env` 넣기

받은 `.env`를 `backend` 폴더 바로 아래에 넣습니다 (깃에 올라가지 않음). **`JWT_SECRET`만 비어 있으니** 아래로 만든 값을 넣습니다 (사람마다 따로).

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

`.env`가 없으면 `cp .env.example .env`로 빈 파일을 만들어도 서버는 켜집니다 (로그인·외부 API만 안 됨). 값마다 설명은 `.env.example`에 있습니다.

### 실행·확인

```bash
cd ~/wcc/backend
source .venv/bin/activate
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

| 주소 | 기대 결과 |
| --- | --- |
| http://127.0.0.1:8000/health | `{"status":"ok"}` |
| http://127.0.0.1:8000/docs | API 문서 화면 |
| http://127.0.0.1:8000/api/v1/places | 관광지 목록 (로컬 데이터 파일 10곳) |

화면까지 보려면 프론트 README대로 프론트를 켜고 **http://127.0.0.1:5173** 을 엽니다 (`localhost`가 아니라 127.0.0.1).

---

## 4. 환경변수

비어 있으면 그 기능만 꺼지거나 임시 동작으로 바뀝니다. 서버가 깨지지는 않습니다.

| 변수 | 쓰는 곳 | 비어 있으면 |
| --- | --- | --- |
| `JWT_SECRET` | 로그인 토큰 서명 | 서버를 다시 켤 때마다 로그인이 풀림 |
| `GOOGLE_*`, `KAKAO_*`, `NAVER_*` | 소셜 로그인 | 그 로그인만 안 됨 |
| `FRONTEND_URL`, `FRONTEND_SIGNUP_URL` | 로그인 후 돌아갈 화면 | 로그인 후 글자만 보임 |
| `MAIL_MODE`, `SMTP_*` | 이메일 인증 코드 | `console`: 메일 대신 서버 터미널에 코드 출력 |
| `STORAGE`, `DATABASE_URL` | 회원·찜·일정 저장 (`db`면 PostgreSQL) | 메모리 저장 (다시 켜면 사라짐) |
| `TMAP_KEY` | 도보 경로 | 직선거리 × 1.3 어림값 |
| `TOUR_API_KEY` | 운영 정보·해설 (한국관광공사·오디) | DB·파일에 있는 값 |
| `SEOUL_API_KEY` | 실시간 혼잡도, 문화행사 | "정보 없음" |
| `AZURE_VISION_ENDPOINT`, `AZURE_VISION_KEY` | 사진 인식 (`DATABASE_URL`도 필요) | 임시 인식기 (`RECOGNITION_ENGINE=stub`과 같음) |
| `AZURE_OPENAI_*` | 연결 설명, 챗봇 답 | 정해 둔 문장 |
| `AZURE_STORAGE_ACCOUNT_URL`, `AZURE_STORAGE_CONTAINER` | 장소 사진·음성 (Blob, 15분짜리 임시 주소) | 서버 폴더 사진 |
| `AZURE_PROFILE_CONTAINER` | 프로필 사진 저장 (Blob 컨테이너, 예: `profiles`) | 서버 폴더 (배포하면 지워짐) |
| `MODERATION_URL` | 닉네임·일정 이름 비속어 판정 모델 서버 | 금칙어 목록만 |
| `OAUTH_TOKEN_KEY` | 카카오·네이버 리프레시 토큰 암호화 | 저장하지 않음 |
| `COOKIE_SECURE`, `CORS_ORIGINS` | HTTPS 배포용 | 로컬은 그대로 |

---

## 5. 테스트

```bash
python -m pip install -r requirements-dev.txt
python -m pytest
```

DB 저장소 시험(`tests/db`)은 `TEST_DATABASE_URL`이 있을 때만 돕니다. 로컬 DB로 돌리는 법:

```bash
docker compose up -d db
DATABASE_URL=postgresql://dev:dev@127.0.0.1:5432/meoningreosin alembic upgrade head
TEST_DATABASE_URL=postgresql://dev:dev@127.0.0.1:5432/meoningreosin python -m pytest tests/db
docker compose stop db
```

시험마다 테이블을 비우므로 진짜 데이터가 있는 DB에는 쓰지 않습니다. PR을 올리면 GitHub Actions(`ci`)가 테스트를 돌립니다.

---

## 6. DB 변경과 배포

### DB 변경 (Alembic)
| 번호 | 내용 |
| --- | --- |
| 0001 | 장소·AI 테이블 |
| 0002 | 앱 테이블 (회원, 찜, 일정, 초대, 대화, 알림 등) |
| 0003 | 오디 검색어 칸 길이 |
| 0004 | 일정 종료일 `itineraries.end_date` |
| 0005 | 코스 대표 사진 `itineraries.thumbnail_place_id` |
| 0006 | 코스 담긴 수 `course_adds` |

새 DB 변경이 든 PR은 **배포 DB에 먼저 적용한 뒤 머지**합니다 (먼저 머지하면 새 칸이 없어 API가 500).
변경은 칸·테이블을 더하는 방식으로 만들어서, 먼저 적용해도 돌고 있는 서버에 영향이 없게 합니다.

```bash
DATABASE_URL=<배포 DB 주소> alembic upgrade head
```

### 배포
- `main`에 머지하면 GitHub Actions(`deploy`)가 이미지를 빌드(ACR)하고 Container App을 새 이미지로 바꾼 뒤 `/health`를 확인합니다.
- 환경변수·비밀값은 Azure 포털의 Container App → 컨테이너 → 환경 변수에서 관리합니다 (깃에 넣지 않음).

---

## 7. 자주 막히는 문제

| 증상 | 해결 |
| --- | --- |
| `Address already in use` | 8000번에 서버가 이미 켜져 있습니다. 켜 둔 터미널에서 `Ctrl+C`로 끄고 다시 실행합니다 |
| 로그인 후 `{"status":"signup_required", ...}` 글자만 보임 | `.env`의 `FRONTEND_URL`, `FRONTEND_SIGNUP_URL`을 채우고 서버를 다시 켭니다 |
| 로그인했는데 로그아웃 상태로 보임 | 프론트를 `localhost`가 아니라 **127.0.0.1:5173** 으로 엽니다 |
| Google 화면에서 "액세스 차단됨" | 강현에게 Google 콘솔 테스트 사용자 추가를 요청합니다 |
| "확인되지 않은 앱" 경고 | 앱이 테스트 상태라서 뜹니다. **계속**을 누릅니다 |
| 가입·찜·일정이 사라짐 | 로컬 기본값이 메모리 저장(`STORAGE=memory`)이라 서버를 다시 켜면 초기화됩니다 |
| `.env`를 고쳤는데 그대로 | `.env`는 서버를 켤 때만 읽습니다. 서버를 다시 켭니다 |
| 서버를 다시 켤 때마다 로그인이 풀림 | `.env`의 `JWT_SECRET`이 비어 있습니다 |
| `.venv`가 동작하지 않음 | 폴더를 옮기거나 이름을 바꾼 경우입니다. `.venv`를 지우고 설치를 다시 합니다 |
| `pip install` 뒤에도 `No module named ...` | `requirements.txt`가 바뀌었습니다. 가상환경을 켠 채로 `python -m pip install -r requirements.txt`를 다시 합니다 |
| 도보 시간 옆에 "추정"이 붙음 | `TMAP_KEY`가 없거나 TMAP 호출이 실패했습니다. 목록 화면은 처음엔 어림값이고 다음 요청부터 TMAP 값이 나옵니다 |
| 사진 인식이 503 "지금은 사진 인식을 할 수 없어요" | Azure 키나 DB 주소가 틀렸거나 DB 방화벽에 내 IP가 없습니다. 로컬에서는 `RECOGNITION_ENGINE=stub`으로 임시 인식기를 씁니다 |
| 사진을 찍어도 늘 "인식 실패, 후보 없음" | 위치 300m 안에 우리 장소가 없거나, DB에 참조 사진 벡터가 없습니다 (AI 레포 `build_index.py`) |
| 다음 장소 추천 칩이 예전(카테고리) 순서 그대로 | DB에 AI 축 벡터(`place_axis_tags`)가 없습니다 (AI 레포 `embed_tags.py`) |
| 이메일 인증 코드 메일이 안 옴 | 로컬은 `MAIL_MODE=console`이라 서버 터미널에 코드가 찍힙니다 |
| 카카오 로그인에서 KOE006 | 카카오 콘솔 **REST API 키 아래** 리다이렉트 URI에 `http://127.0.0.1:8000/api/v1/auth/oauth/kakao/callback`이 있는지 확인합니다 |
| 네이버 로그인에서 "권한이 없습니다" | 네이버 앱이 개발 중이라 멤버관리에 등록된 아이디만 됩니다. 강현에게 등록을 요청합니다 |
| 받은 `.env`가 적용되지 않음 | 파일 이름이 정확히 `.env`인지(앞에 점, 뒤에 `.txt` 없이), `backend` 폴더 바로 아래에 있는지 확인합니다 |
