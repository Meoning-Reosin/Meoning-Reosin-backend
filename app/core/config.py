"""앱 전체 설정. 값은 환경변수나 프로젝트 폴더의 .env 파일에서 읽는다.

비밀값(Client Secret, JWT 비밀키)은 .env에만 두고 깃에 올리지 않는다.
어떤 값이 필요한지는 .env.example을 본다.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Google OAuth (Google Cloud Console의 웹 애플리케이션 클라이언트)
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://127.0.0.1:8000/api/v1/auth/oauth/google/callback"

    # 카카오 로그인 (카카오 디벨로퍼스 > 앱 > 플랫폼 키 > REST API 키)
    kakao_client_id: str = ""  # REST API 키
    kakao_client_secret: str = ""  # REST API 키 아래 클라이언트 시크릿
    kakao_redirect_uri: str = "http://127.0.0.1:8000/api/v1/auth/oauth/kakao/callback"

    # 네이버 로그인 (네이버 개발자센터 > Application > 내 애플리케이션)
    naver_client_id: str = ""
    naver_client_secret: str = ""
    naver_redirect_uri: str = "http://127.0.0.1:8000/api/v1/auth/oauth/naver/callback"

    # 이메일 인증·비밀번호 재설정 메일
    # console: 메일을 보내지 않고 서버 로그에 코드를 찍는다 (로컬 개발 기본값, 앱 비밀번호를 나누지 않아도 됨)
    # smtp: 실제로 보낸다 (Gmail: smtp.gmail.com, 465, 계정 + 앱 비밀번호)
    mail_mode: str = "console"
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 465
    smtp_username: str = ""
    smtp_password: str = ""  # Gmail 앱 비밀번호 (계정 비밀번호 아님)
    mail_from: str = ""  # 비우면 smtp_username
    mail_from_name: str = "워크크"

    # JWT. 비어 있으면 서버를 켤 때마다 임시 비밀키를 만든다(재시작하면 로그인이 풀림).
    jwt_secret: str = ""
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 60
    refresh_token_days: int = 14
    signup_token_minutes: int = 10

    # 로그인이 끝난 뒤 돌아갈 프론트 주소. 비어 있으면 콜백이 결과를 JSON으로 보여준다(개발용).
    frontend_url: str = ""
    # 처음 로그인한 사람이 갈 약관 동의 화면 주소. 비어 있으면 frontend_url을 쓴다.
    frontend_signup_url: str = ""

    # 쿠키에 Secure를 붙일지. HTTPS로 배포할 때 true로 바꾼다.
    cookie_secure: bool = False

    # 이 서버를 부를 수 있는 프론트 주소들. 쉼표로 구분 (예: http://127.0.0.1:5500)
    cors_origins: str = ""

    # 외부 API 키 (app/external). 비어 있으면 그 기능은 임시 데이터나 "정보 없음"으로 동작한다.
    seoul_api_key: str = ""  # 서울 열린데이터광장: 실시간 도시데이터(혼잡도), 문화행사
    tour_api_key: str = ""  # 공공데이터포털: 한국관광공사 국문·영문 관광정보, 오디 (일반 인증키 Decoding)
    tmap_key: str = ""  # 확장안: 도보 경로 (Q-50)
    odsay_key: str = ""  # 확장안: 대중교통 경로 (Q-50)

    # Azure AI Vision (사진 인식). 셋 다 있어야 진짜 인식기를 쓰고, 하나라도 비면 임시 인식기를 쓴다.
    azure_vision_endpoint: str = ""
    azure_vision_key: str = ""
    # Azure OpenAI (연결 설명 RAG). 넷 다 있고 database_url도 있어야 진짜 설명기를 쓰고, 아니면 템플릿 문장을 쓴다.
    azure_openai_endpoint: str = ""
    azure_openai_key: str = ""
    azure_openai_chat_deployment: str = ""  # 설명을 쓰는 chat 모델 배포 이름
    azure_openai_embed_deployment: str = ""  # 칩 태그를 임베딩하는 모델 배포 이름 (문단을 만든 모델과 같아야 함)
    # PostgreSQL 주소 (예: postgresql://계정:비밀번호@서버:5432/DB?sslmode=require). 지금은 사진 인식 참조 벡터만 읽는다.
    database_url: str = ""
    # 회원·찜 같은 서비스 데이터를 어디에 둘지: memory(기본, 서버를 다시 켜면 사라짐) / db(DATABASE_URL의 PostgreSQL).
    # db로 바꾸기 전에 그 DB에 alembic upgrade head로 테이블을 만들어 둔다. 사진 인식 벡터는 이 값과 상관없이 DB를 읽는다.
    storage: str = "memory"
    # 카카오·네이버 리프레시 토큰을 DB에 암호화해서 저장할 때 쓰는 Fernet 키(44자, app/core/token_cipher.py). 비거나 틀리면 저장하지 않는다.
    oauth_token_key: str = ""
    # 비속어 검사 모델 서버 주소 (ML 파트, app/moderation). 비어 있으면 금칙어 목록만으로 검사한다.
    # 예: http://127.0.0.1:8100/moderate  POST {"text": "...", "field": "nickname"} → {"blocked", "labels", "score", "model_version"}
    moderation_url: str = ""
    azure_storage_account_url: str = ""
    azure_storage_container: str = "curated"
    # 프로필 사진을 올릴 Blob 컨테이너 (비공개, 예: profiles). 비우면 서버 폴더(PROFILE_IMAGE_DIR)에 저장한다.
    # 서버 관리 ID에 이 컨테이너의 Storage Blob Data Contributor 역할이 있어야 한다. AZURE_STORAGE_ACCOUNT_URL도 필요.
    azure_profile_container: str = ""

    @property
    def vision_configured(self) -> bool:
        return bool(self.azure_vision_endpoint and self.azure_vision_key and self.database_url)

    @property
    def rag_configured(self) -> bool:
        return bool(
            self.azure_openai_endpoint
            and self.azure_openai_key
            and self.azure_openai_chat_deployment
            and self.azure_openai_embed_deployment
            and self.database_url
        )

    @property
    def google_configured(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret)

    def oauth_configured(self, provider: str) -> bool:
        """카카오·네이버 키가 다 있는지. 카카오는 시크릿을 쓰지 않는 앱도 있어 ID만 있으면 된다."""
        if provider == "kakao":
            return bool(self.kakao_client_id)
        if provider == "naver":
            return bool(self.naver_client_id and self.naver_client_secret)
        return False

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
