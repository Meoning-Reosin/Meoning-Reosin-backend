from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

Language = Literal["ko", "en"]


Provider = Literal["google", "kakao", "naver", "email"]


class UserResponse(BaseModel):
    id: int
    email: str | None = Field(description="카카오 가입자는 비어 있을 수 있음")
    nickname: str
    profile_image_url: str | None
    language: Language
    provider: Provider = Field(description="가입 경로")
    created_at: datetime


class ConsentsResponse(BaseModel):
    terms: bool = Field(description="이용약관 동의 (필수)")
    privacy: bool = Field(description="개인정보 수집·이용 동의 (필수)")
    location: bool = Field(description="위치 정보 이용 (선택)")
    camera: bool = Field(description="카메라·사진 접근 (선택)")
    photo_training: bool = Field(description="업로드 사진을 인식 개선에 활용 (선택)")
    terms_version: str | None
    updated_at: datetime | None


class GoogleCallbackResponse(BaseModel):
    """프론트 주소가 설정되지 않았을 때(개발용) 콜백이 돌려주는 결과. 카카오·네이버도 같은 모양."""

    status: Literal["logged_in", "signup_required"]
    email: str | None
    name: str
    user: UserResponse | None = None


class SignupRequest(BaseModel):
    agree_terms: bool = Field(description="이용약관 동의 (필수, true여야 함)")
    agree_privacy: bool = Field(description="개인정보 수집·이용 동의 (필수, true여야 함)")
    terms_version: str = Field("2026-11-27", max_length=20, description="동의한 약관 버전")
    agree_location: bool = False
    agree_camera: bool = False
    agree_photo_training: bool = False
    nickname: str | None = Field(None, min_length=2, max_length=20, description="비우면 소셜 계정 이름")
    language: Language = "ko"


class EmailCodeRequest(BaseModel):
    email: EmailStr


class EmailSignupRequest(SignupRequest):
    """이메일 가입 마치기: 받은 인증 코드 + 비밀번호 + 닉네임 + 약관 동의를 한 번에 보낸다."""

    email: EmailStr
    code: str = Field(min_length=6, max_length=6, description="메일로 받은 6자리 숫자")
    password: str = Field(min_length=1, max_length=128, description="8~64자, 영문과 숫자 포함")
    nickname: str = Field(min_length=2, max_length=20)


class EmailLoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class ChangePasswordRequest(BaseModel):
    """로그인한 이메일 회원이 비밀번호를 바꾼다."""

    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=128, description="8~64자, 영문과 숫자 포함")


class PasswordResetRequest(BaseModel):
    email: EmailStr
    code: str = Field(min_length=6, max_length=6)
    new_password: str = Field(min_length=1, max_length=128, description="8~64자, 영문과 숫자 포함")


class UpdateMeRequest(BaseModel):
    nickname: str | None = Field(None, min_length=2, max_length=20)
    language: Language | None = None


class UpdateConsentsRequest(BaseModel):
    location: bool | None = None
    camera: bool | None = None
    photo_training: bool | None = None


class RefreshResponse(BaseModel):
    expires_in: int = Field(description="새 액세스 토큰의 남은 시간(초)")
