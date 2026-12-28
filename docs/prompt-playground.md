# 지시문 연습장 (Phoenix Playground)

AI에게 주는 지시문을 화면에서 바꿔 가며 시험하는 곳입니다. **원본은 코드입니다.** 서버는 Phoenix의 지시문을 읽지 않아, Phoenix에서 고쳐도 서비스는 바뀌지 않습니다.

## 켜고 올리기

```bash
podman compose -f infra/compose.yml up -d phoenix   # 이미 켜져 있으면 생략
uv run python -m globee.phoenix_prompts             # http://localhost:6006/prompts 에 올림
```

코드의 지시문이 바뀐 것만 새 버전이 됩니다. 함께 올라가는 예시 입력은 모두 지어낸 글입니다.

| 이름 | 쓰는 곳 |
| --- | --- |
| `dog-listing` | 탐지견: 매물 글 읽기 |
| `forge-sort` | 제련소: 일기 정리 |
| `bot-pick-job` | 말로 시키기: 어느 일인지 고르기 |
| `calendar-event` | 캘린더: 글에서 일정 뽑기 |
| `fridge-receipt`, `fridge-recipes` | 냉장고: 영수증, 레시피 |
| `organizer-event-kind`, `organizer-pick`, `organizer-ideas` | 모임: 일정 종류, 추천, 활동 제안 |

## 써 보기

1. http://localhost:6006/playground 를 엽니다.
2. 불러오기 메뉴에서 위 이름과 버전을 고릅니다.
3. AI 키를 직접 넣습니다. 둘 중 하나입니다.
   - Playground의 **API Keys** 메뉴: 이 브라우저에만 저장됩니다(권장).
   - **Settings → AI Providers**의 Secrets: Phoenix 서버에 저장됩니다. 지금 설정은 로그인이 꺼져 있어(`infra/compose.yml`) 이 컴퓨터(127.0.0.1)에서 접속하면 누구나 그 키를 쓸 수 있습니다.
4. 지시문이나 예시를 고치고 실행합니다. 실행할 때마다 AI 비용이 듭니다.

**실제 일기, 매물 글, 영수증은 붙여 넣지 마세요.** 지어낸 글만 씁니다.

Playground에서는 코드의 추가 검사(글에 없는 값 버리기, 위험한 말 규칙 등)가 돌지 않습니다. 사진 입력도 올리지 않습니다.

## 좋은 것을 코드로 옮기기

Phoenix에서 저장한 버전은 코드로 저절로 옮겨지지 않습니다. 바꾼 문장을 해당 지시문 상수에 직접 고치고, 시험을 돌린 뒤 PR을 만듭니다.
