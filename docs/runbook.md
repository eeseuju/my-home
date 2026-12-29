# 운영 안내: 캘린더 · 정리 · 냉장고 요정

## 켜기

```powershell
uv sync
uv run --env-file .env python -m globee.core.db
uv run --env-file .env python -m globee.bot
```

매일 09:00·18:00의 자동 실행은 API 서버가 맡는다. 다른 터미널에서 함께 켠다.

```powershell
uv run --env-file .env uvicorn globee.main:app
```

끄기는 각 터미널에서 Ctrl+C. 승인 대기는 DB에 있어서 다시 켜면 이어진다.

## 카드의 결과가 뜻하는 것

| 결과 | 뜻 | 할 일 |
| --- | --- | --- |
| ❌ FAILED | 외부가 바뀌지 않았다 | 카드가 다시 오거나, 명령을 다시 쓴다 |
| ↩️ COMPENSATED | 바꿨다가 되돌렸다 | 원인을 고친 뒤 새로 요청한다 |
| 🆘 MANUAL_REQUIRED | 남은 변경이 있거나 결과를 모른다 | 아래 순서로 직접 확인한다 |

## 탐지견 매물이 다시 검사되지 않을 때

기한이 지났거나(`EXPIRED`) 되돌린(`COMPENSATED`) 매물은 같은 글을 다시 넣어도 돌아가지 않는다. 7일 안이면 "다시 실행"(`POST /runs/{run_id}/retry`)을 쓸 수 있다. 그 뒤에는 매물을 지우고(README의 지우는 방법) 다시 넣는다.
지워도 전에 만든 캘린더 일정과 할 일은 남는다. 다시 승인하면 또 생길 수 있으니 필요 없는 것은 직접 지운다.

## 탐지견 원문 암호화(007_dog_secure.sql) 적용 순서

공용 DB를 쓰는 모든 환경이 새 코드와 `DOG_ENCRYPTION_KEY`를 갖춘 뒤에 007을 공용 DB에 적용한다.

## MANUAL_REQUIRED 복구

담당: 승인한 사람(글로브 주인).

1. Neon의 SQL 편집기에서 실행을 찾는다.

```sql
select id, status, external_ids, errors from runs
where status = 'MANUAL_REQUIRED' order by created_at desc limit 5;

select at, event, from_status, to_status, actor, detail
from audit where run_id = '<위의 id>' order by id;
```

2. `external_ids`에 `calendar.update_event`나 `calendar.create_event`가 있으면 캘린더를 열어 본다.
   제목이 바뀌어 있으면 원래대로 고치거나, 그대로 두기로 정한다.
3. Discord 채널에 같은 계획 카드가 있는지 본다. 필요 없으면 지운다.
4. 계속하려면 새로 요청한다. 같은 실행을 다시 보내지 않는다. `runs`를 직접 고치지 않는다.

## 한계

- 여러 서비스를 한 번에 되돌리는 것을 보장하지 않는다. 보상은 순서대로 하고, 안 되면 사람에게 넘긴다.
- 봇이 카드를 올린 직후 꺼지면 같은 카드가 두 번 보일 수 있다. 답은 한 번만 받는다.
- 봇과 API 서버는 하나씩만 켠다.

## 시험이 끝난 뒤 정리

시험 캘린더의 일정과 Discord 카드를 지운다. 영수증 사진은 읽은 직후, 늦어도 7일 뒤 요정이 지운다.

# 번역 요정

고객 메일의 음성·영상을 받아써서 한국어 ↔ 영어로 옮긴다. 쓰는 사람의 노트북에서만 돈다.

## 처음 한 번

`.env`의 "번역 요정" 칸을 채우고 ffmpeg를 깐 뒤에 실행한다. 두 번째 명령은 몇 GB를 받는다.

```powershell
uv run --env-file .env python -m globee.core.db
uv sync --group speech
uv run --env-file .env python -m globee.adapters.google_login
uv run --env-file .env python -m globee.install
```

## 켜기

봇과 이 프로그램을 켠다. 5분마다 메일을 보고, 받아쓰기와 번역을 한다. API 서버는 없어도 된다.

```powershell
uv run --env-file .env --group speech python -m globee.agents.translator
```

- 실행은 하나만 켠다. 도중에 꺼도 끝낸 단계는 다시 하지 않는다.
- 소리는 밖으로 나가지 않는다. 받아쓴 글은 번역할 때 OpenAI로 간다.
- 고객 주소, 메일 제목, 파일 이름은 DB에 남기지 않는다. 노트북의 `의뢰정보` 폴더에만 두고, 봇이 카드를 올릴 때 읽어 붙인다.
- 링크가 막혔으면 파일을 모두 직접 받아 작업 폴더의 `원본`에 넣고 카드의 "다시 시도"를 누른다.
- 결과는 원문과 번역의 `.srt`와 `.txt`다. 네 파일의 번호와 시간이 같다. `.srt`는 자막 프로그램에 넣는다. `.txt`는 눈으로 보는 파일이고, 확인할 자막의 번호 옆에 `[❓ 이슈]`를 단다.
- 번역문은 다듬기와 확인을 최대 3번 돌며 말투와 줄바꿈을 고친다. 한국어 한 줄은 20자이고, 꾸미는 말이 떨어질 때만 24자까지 쓴다. 끝내 통과하지 못한 자막에도 ❓를 단다. 검토하는 AI의 답이 3번 모두 형식에 맞지 않으면 그때까지 가장 나은 번역을 쓰고 `[❓ 검토 요망]`만 단다.
- 화자 구분은 [pyannote community-1](https://huggingface.co/pyannote/speaker-diarization-community-1)(CC-BY-4.0)을 쓴다.
