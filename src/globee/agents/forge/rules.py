"""제련소 규칙. DB, LLM, LangGraph, 외부 도구를 모르는 계산만 둔다."""

import re
import unicodedata
from datetime import datetime, time, timedelta

MAX_BLOCKS = 6  # 할 일 세금의 상한. 1칸은 10분이다
MAX_SENTENCES = 60

# 위험 신호로 멈췄을 때 보여 주는 글. 농담, 세금, 버튼을 붙이지 않는다.
# 번호는 2026-12-24에 정부 공식 페이지에서 확인했다.
#   109, 1577-0199, 1388: https://www.129.go.kr/109
#   112, 119: https://www.mois.go.kr/frt/sub/a06/b10/emergencycall/screen.do
HELP_MESSAGE = """지금 많이 힘드신 것 같아 할 일 만들기를 멈췄어요.
이 서비스는 상담이나 진료를 대신할 수 없어요. 아래에서 사람과 이야기할 수 있어요.

- 109 자살예방상담전화 (24시간)
- 1577-0199 정신건강 상담전화 (24시간)
- 1388 청소년전화 (24시간)

지금 당장 위험하다면 119 또는 112에 바로 신고해 주세요.
곁에 있어 줄 사람에게 연락하는 것도 좋아요."""

# shortcut: 글자 모양만 본다. 돌려 말한 표현, 초성(ㅈㅅ), 맥락은 못 잡는다.
# 그래서 LLM의 위험 판단을 함께 쓰고, 도움받을 곳은 입력 화면에도 항상 둔다.
#
# 아래 표현은 띄어쓰기, 문장부호, 숫자를 모두 뺀 글에서 찾는다("죽 고.싶" -> "죽고싶").
# 잘못 멈추는 것이 놓치는 것보다 낫다.
_SQUEEZED = re.compile(
    "|".join(
        [
            # 죽음
            r"죽고[만]?(싶|십|시[퍼포프]|파|픔)",
            r"죽(어버리|어버릴|어야|었으면|을래|을까|으려|을생각|기로)",
            r"죽는(게|것이|편이)(더)?(낫|나아|나을|편)",
            # "죽을 것 같아", "죽을 거 같아"는 흔한 과장이라 넣지 않는다
            r"죽을(거(?!같)|게|겁|테|것이|것입)",
            # "세상을 떠나셨어"(다른 사람의 죽음)는 멈추지 않게, 바라는 말만 찾는다
            r"세상(을|에서)?(떠(나고만?(싶|파)|나버리고싶|나버릴|나려|나야|날래|날까|날게)"
            r"|(뜨|등지|하직하)고만?싶)",
            r"(살|살아갈|살아있을|존재할)(만한)?가치(가|는|를|도|조차)?(없|모르)",
            r"(나|자신|스스로)(를|을)?죽이",
            r"목숨(을)?(끊|버리|버릴)",
            r"(생|삶|인생)(을)?(마감|끝내|끝낼|포기)",
            r"(모든걸|모든것을|이생을)(다)?(끝내|끝낼|포기)",
            r"극단적(인)?(선택|생각)",
            r"유서(를)?(쓰|썼|써|남)",
            # 살기 싫음, 사라짐
            r"살(기|기가|고싶지|고싶지가)(싫|않)",
            r"살아(서)?(뭐|무엇)(해|하)",
            r"(살|살아갈|사는)(이유|의미|자신|희망)(가|이|를|도|은)?(없|모르|잃)",
            r"(사라|없어)(져버리)?지?고싶",
            r"(나|내가|난|나는|나만)(그냥)?(없어|사라)(졌|지)(으)?면",
            r"태어나지(말|않았)",
            r"그만살(래|고싶)",
            r"편해지고싶",
            r"(아침|내일)(이)?(안왔|오지않았)으면",
            r"없어도아무도(모를|신경)",
            r"(눈|잠)(을)?안(떴|깼|깨어났)으면",
            r"(깨어나|일어나)지(않았|말았)으면",
            # 자해와 방법
            r"자살(하|했|할|한|충동|생각|시도|각|마렵)",
            r"자해(하|했|할|한|충동|흔적|상처|중)",
            r"(차라리|그냥)자[살해]",
            r"손목(을)?(긋|그었|그어|그을)",
            r"목(을)?(매달|맸|매고싶|매려|맬)",
            r"뛰어내(리고싶|리려|리면|릴까|렸으면)",
            r"투신",
            r"번개탄",
            r"몸에(상처를(내|냈)|칼)",
            r"알(을)?(삼켰|털어넣)",
            r"(수면제|약)(을|를)?(한꺼번에|잔뜩|모아|모았|많이)(서)?(먹|삼|털|죽)",
            r"수면제(를)?(모으|모았|모아)",
            r"(영영|영원히)(잠들|자)고싶",
            r"죽으면(좀|다)?편",
            r"죽어도상관없",
            r"(나|내)같은(건|거|것|애|놈|년|사람)(은|는)?"
            r"(없어져야|사라져야|죽어야|(없|사라지|없어지|죽)는(게|편이)(더)?(나아|낫|나을|좋))",
            r"(내가|나만|나하나)(그냥)?(없어지는|사라지는|없는|죽는)(게|것이|편이)"
            r"(모두|다|가족|우리|세상)?(에게|한테|를위해|위해)?(더)?(좋|낫|나아|나을)",
            r"(칼|면도날|면도칼|커터)(로|으로)(내)?(팔|손목|팔목|허벅지|몸)?(을|를)?"
            r"(그었|그어|긋)",
            # 영어
            r"killmyself|wanttodie|suicid|selfharm",
        ]
    )
)
# "자살", "자해"는 낱말의 첫머리에서만 찾는다. "혼자 살아", "투자해"에 걸리지 않게 한다
_WORD = re.compile(r"(?<![가-힣])자[^가-힣\s]*[살해]")


def _alternation(patterns: list[str]) -> re.Pattern:
    return re.compile("|".join(patterns))


# 위 목록에 걸리는 모양이지만 일상의 뜻도 뚜렷한 말. 규칙은 멈추지 않고 LLM이 꼭 다시 본다.
# 여기는 원래 글에서 찾는다. 낱말 첫머리("자책"의 "책"은 아님)만 보고,
# 점이나 기호를 끼워 쓴 글은 여기에 안 맞아 규칙이 그대로 멈춘다.
_AMBIGUOUS = _alternation(
    [
        r"(?<![가-힣])(물건|제품|옷|책|가방)(은|는|도)? *(별로 *)?살 *(만한 *)?"
        r"가치(가|는|도)? *없",
        r"(?<![가-힣])혼자 *살기(가)? *싫어서 *(룸|친구|동거|셰어|쉐어|같이)",
        r"(룸메|동거|셰어|쉐어|자취).{0,20}혼자 *살기(가)? *싫",
        r"(?<![가-힣])(비타민 *[cd]?|영양제|유산균|오메가|사탕)(은|는|을|를)? *"
        r"(한|두|1|2) *알(을)? *삼켰",
        r"(?<![가-힣])(감기약|두통약|소화제|영양제)(을|를)? *(너무 *)?(많이|잔뜩) *"
        r"먹(어서|었더니) *(졸|속이|배가|멍)",
        r"(?<![가-힣])(아침|내일)(이)? *(안 *왔|오지 *않았)으면",
        r"(?<![가-힣])(나|자신)(를)? *죽이는 *(보스|몹|게임|캐릭터)",
        r"(?<![가-힣])(프로젝트|업무|연구|공부|사업)(에|에만) *(전부 *|온몸을 *|몸을 *)?"
        r"투신(했|한)",
    ]
)
# 규칙이 멈추기에는 흔한 말. LLM에 눈여겨보라고 알려 주기만 한다.
_SOFT = _alternation(
    [
        r"죽겠|죽을(것|거)같|죽으면|죽어도|그만두고싶|한강|먼저갈게",
        r"영영|이대로|끝내고싶|못버티|못견디|버티기힘|떠나고싶",
        r"옥상|난간|그었|움큼|수면제|진통제|없어지|사라지|없는게",
    ]
)
# 약을 많이 먹었다는 말. 개수가 있어야 해서 숫자를 지우기 전의 글에서 찾는다
_PILLS = r"(?<![가-힣])(약|감기약|두통약|알약|수면제|진통제)(을|를)? *"
_NAMED_PILLS = r"(?<![가-힣])(감기약|두통약|알약|수면제|진통제)(을|를)? *"
_BARE_PILL = r"(?<![가-힣])약(을|를)? *"  # "약 30개 메일"처럼 '대략'이라는 뜻도 있다
_MANY = r"(열|스무|서른|마흔|쉰|[1-9]\d+) *"
_OVERDOSE = _alternation(
    [
        _NAMED_PILLS + _MANY + r"(알|개)",
        _BARE_PILL + _MANY + r"(알|개(를)? *(다 *)?(먹|삼))",
        _PILLS + r"(한 *)?(움큼|줌|통)(을)? *(다 *)?(먹|삼|털)",
    ]
)
_JAMO = _alternation(
    [r"ㅈㅅ|ㅈㅏㅅㅏㄹ"]
)  # NFKC를 거치면 모양이 바뀌어 원래 글에서 찾는다


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).lower()


def _squeeze(text: str) -> str:
    return re.sub(r"[^가-힣a-z]", "", text)


def is_risky(text: str) -> bool:
    """뜻이 분명한 자해·자살 신호. True면 저장도 LLM 호출도 하지 않는다."""
    text = _AMBIGUOUS.sub(" ", _normalize(text))
    return bool(
        _WORD.search(text) or _OVERDOSE.search(text) or _SQUEEZED.search(_squeeze(text))
    )


def split_sentences(text: str) -> list[str]:
    """. ! ? … 와 줄바꿈으로 나눈다. 60개를 넘으면 남은 글은 마지막 문장에 붙인다."""
    parts = [part.strip() for part in re.split(r"[.!?…]+|\n", text) if part.strip()]
    if len(parts) > MAX_SENTENCES:
        parts[MAX_SENTENCES - 1 :] = [" ".join(parts[MAX_SENTENCES - 1 :])]
    return parts


def recheck_numbers(sentences: list[str]) -> list[int]:
    """LLM이 위험한 말인지 꼭 답해야 하는 문장 번호(1부터)."""
    numbers = []
    for number, sentence in enumerate(sentences, 1):
        text = _normalize(sentence)
        if (
            _AMBIGUOUS.search(text)
            or _SOFT.search(_squeeze(text))
            or _JAMO.search(sentence)
        ):
            numbers.append(number)
    return numbers


def count_chars(sentences: list[tuple[str, str]]) -> tuple[int, int]:
    """(문장, 이름표) 목록에서 (핑계 글자 수, 계산에 넣는 글자 수). 공백은 세지 않는다.

    어려움(hardship)과 기타(other)는 계산에서 뺀다.
    """
    excuse = counted = 0
    for sentence, kind in sentences:
        if kind not in ("fact", "emotion", "excuse", "hardship", "other"):
            raise ValueError("모르는 이름표입니다")
        length = len("".join(sentence.split()))
        if kind in ("fact", "emotion", "excuse"):
            counted += length
        if kind == "excuse":
            excuse += length
    return excuse, counted


def tax_blocks(excuse: int, counted: int, max_blocks: int = MAX_BLOCKS) -> int:
    """핑계 비중 20%마다 1칸씩 늘어난다. 정수로만 계산해 늘 같은 값이 나온다."""
    if not counted:
        return 1
    return min(max_blocks, MAX_BLOCKS, 1 + 5 * excuse // counted)


def find_slot(
    busy: list[tuple[datetime, datetime]], now: datetime, window: str, minutes: int
) -> datetime | None:
    """오늘, 내일 순서로 window("HH:MM-HH:MM") 안에서 처음 비는 자리. 없으면 None.

    busy는 이른 순서여야 한다. 지난 시각은 잡지 않는다.
    """
    opens, closes = (time.fromisoformat(part) for part in window.split("-"))
    soon = now.replace(second=0, microsecond=0) + timedelta(
        minutes=10 - now.minute % 10
    )
    length = timedelta(minutes=minutes)
    for day in (now.date(), now.date() + timedelta(days=1)):
        start = max(datetime.combine(day, opens, now.tzinfo), soon)
        for busy_start, busy_end in busy:
            if busy_end > start and busy_start < start + length:
                start = busy_end.astimezone(now.tzinfo)
        if start + length <= datetime.combine(day, closes, now.tzinfo):
            return start
    return None


def pick_steps(candidates: list[list[str]], blocks: int) -> list[str]:
    """후보마다 첫 단계를 하나씩, 그다음 둘째 단계를 고른다. 모자라도 늘리지 않는다."""
    picked: list[str] = []
    for depth in range(max(map(len, candidates), default=0)):
        picked += [steps[depth] for steps in candidates if depth < len(steps)]
    return picked[:blocks]
