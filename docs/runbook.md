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
