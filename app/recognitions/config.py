"""사진 인식 설정값. 환경변수(.env)로 바꿀 수 있다.

Azure 주소·키와 DATABASE_URL은 비밀값이라 app/core/config.py(Settings)에 있다.
"""

import os

# 1등 유사도가 이 값 이상이면 인식 성공. AI 파트 실험 기준 0.85 (AI 레포 README의 Model Contract와 같게)
CONFIDENCE_THRESHOLD = float(os.getenv("RECOGNITION_CONFIDENCE_THRESHOLD", "0.85"))

# 업로드 사진 최대 용량 (MB)
MAX_IMAGE_MB = int(os.getenv("RECOGNITION_MAX_IMAGE_MB", "10"))
MAX_IMAGE_BYTES = MAX_IMAGE_MB * 1024 * 1024

# 위치가 있으면 이 반경(m) 안의 장소만 후보로 본다. 임시 인식기의 location 모드도 같은 값을 쓴다.
# (예전 이름 RECOGNITION_STUB_RADIUS_M도 받아 준다)
RADIUS_M = int(os.getenv("RECOGNITION_RADIUS_M") or os.getenv("RECOGNITION_STUB_RADIUS_M") or "300")

# 실패했을 때 보여 줄 후보 수 (REC-08, 명세서 3번 candidates 최대 3곳)
CANDIDATE_COUNT = int(os.getenv("RECOGNITION_TOP_K", "3"))

# 어떤 인식기를 쓸지: auto(Azure 키·DB 주소가 다 있으면 Azure, 아니면 임시) / azure / stub
ENGINE = os.getenv("RECOGNITION_ENGINE", "auto")

# --- Azure AI Vision (진짜 인식기) ---
# 참조 벡터를 만든 모델과 같아야 비교할 수 있다 (AI 레포 build_index.py의 VISION_MODEL_VERSION)
VISION_MODEL_VERSION = os.getenv("VISION_MODEL_VERSION", "2023-04-15")
VISION_API_VERSION = "2024-02-01"  # REST 형식 버전 (공식 문서 기준, build_index.py와 같게. 바꾸지 않음)
VISION_TIMEOUT_S = float(os.getenv("VISION_TIMEOUT_S", "10"))
EMBEDDING_DIM = 1024  # vector(1024)

# --- 임시 인식기 (Azure·DB가 없을 때) ---
# fixed: 늘 STUB_FIXED_PLACE_ID로 성공 / location: 반경 안 장소면 성공, 아니면 실패+후보 / fail: 늘 실패+후보
STUB_MODE = os.getenv("RECOGNITION_STUB_MODE", "fixed")
STUB_FIXED_PLACE_ID = int(os.getenv("RECOGNITION_STUB_PLACE_ID", "1"))
