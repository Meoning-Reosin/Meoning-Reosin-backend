"""워크크 백엔드.

.env를 환경변수로 먼저 읽어 둔다. Settings(app/core/config.py)는 .env를 직접 읽지만,
기능별 config.py(사진 인식 기준값, 추천 반경 등)는 os.getenv로 읽으므로 이게 없으면 .env 값이 무시된다.
이미 있는 환경변수(배포 환경에서 넣은 값)는 덮어쓰지 않는다.
"""

from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=False)
