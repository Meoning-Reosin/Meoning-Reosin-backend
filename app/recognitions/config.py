"""사진 인식 설정값. 환경변수로 바꿀 수 있다 (1차 임시값)."""

import os

# 이 값 이상이면 인식 성공으로 본다. 모델 확정 후 조정.
CONFIDENCE_THRESHOLD = float(os.getenv("RECOGNITION_CONFIDENCE_THRESHOLD", "0.6"))

# 업로드 사진 최대 용량 (MB)
MAX_IMAGE_MB = int(os.getenv("RECOGNITION_MAX_IMAGE_MB", "10"))
MAX_IMAGE_BYTES = MAX_IMAGE_MB * 1024 * 1024

# --- 임시 인식기 (client.StubRecognizer). Azure·DB가 붙으면 쓰지 않는다 ---
# fixed: 늘 STUB_FIXED_PLACE_ID로 성공 / location: 반경 안 장소면 성공, 아니면 실패+후보 / fail: 늘 실패+후보
STUB_MODE = os.getenv("RECOGNITION_STUB_MODE", "fixed")
STUB_FIXED_PLACE_ID = int(os.getenv("RECOGNITION_STUB_PLACE_ID", "1"))
STUB_MATCH_RADIUS_M = int(os.getenv("RECOGNITION_STUB_RADIUS_M", "300"))

# 실패했을 때 보여 줄 후보 수 (REC-08)
CANDIDATE_COUNT = 3
