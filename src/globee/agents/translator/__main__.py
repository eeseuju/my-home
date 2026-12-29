"""번역 작업 프로그램. 하나만 켠다.

실행: uv run --env-file .env --group speech python -m globee.agents.translator
"""

from globee.agents.translator.worker import Worker
from globee.core.log import setup_logging

if __name__ == "__main__":
    setup_logging()
    print("번역할 일을 기다려요. 끄려면 Ctrl+C")
    try:
        Worker().run_forever()
    except KeyboardInterrupt:
        print("껐어요. 하던 일은 다시 켜면 이어서 해요")
