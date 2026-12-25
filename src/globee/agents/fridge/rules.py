"""냉장고 요정의 판단 규칙. DB, LLM, 외부 API를 모른다."""

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

SEOUL = ZoneInfo("Asia/Seoul")
Have = Literal["yes", "no", "unsure"]

# 집에 늘 있을 법한 것. 재고에 없어도 "없다"고 보지 않고 물어본다
PANTRY = {
    "소금",
    "설탕",
    "후추",
    "간장",
    "국간장",
    "진간장",
    "고추장",
    "된장",
    "고춧가루",
    "식용유",
    "올리브유",
    "참기름",
    "들기름",
    "식초",
    "맛술",
    "깨",
    "밀가루",
    "쌀",
    "다진마늘",
}
IGNORED = {"물", "얼음"}  # 사지 않는 것
PUBLIC = "public:"  # 공공 레시피 DB에서 온 레시피의 sheet_key 앞머리
SAME = {"달걀": "계란", "파": "대파", "통깨": "깨", "참깨": "깨", "후춧가루": "후추"}
COLUMNS = {
    "title": ("레시피명", "요리명", "음식명", "이름", "제목", "title", "name"),
    "kind": ("종류", "분류", "유형", "카테고리", "category", "kind", "type"),
    "ingredients": ("재료", "준비물", "ingredients"),
    "steps": ("조리법", "조리순서", "만드는법", "만드는방법", "방법", "steps"),
    "url": ("인스타링크", "원본링크", "링크", "출처", "url", "link", "source"),
}


@dataclass
class Stock:
    name: str
    tracking: str
    quantity: float | None = None
    unit: str = ""
    level: str = "unsure"
    checked_at: datetime | None = None


@dataclass
class Need:
    name: str
    quantity: float | None = None
    unit: str = ""


@dataclass
class Recipe:
    id: str
    title: str
    needs: list[Need]
    public: bool = False  # 공공 레시피 DB에서 온 것. 내 시트 레시피보다 뒤에 보여 준다


@dataclass
class Fit:
    recipe: Recipe
    missing: list[Need] = field(default_factory=list)
    unsure: list[str] = field(default_factory=list)


def standard(name: str) -> str:
    """빈칸과 괄호를 빼고, 부르는 이름이 여럿이면 하나로 맞춘다."""
    plain = re.sub(r"\([^)]*\)|\s", "", name)
    return SAME.get(plain, plain)


def column(row: dict[str, str], name: str) -> str:
    cells = {re.sub(r"\s", "", key).lower(): value for key, value in row.items()}
    return next((cells[c] for c in COLUMNS[name] if cells.get(c)), "")


def read_recipe(row: dict[str, str]) -> dict | None:
    """시트 한 줄. 이름이 없거나 레시피가 아니면 None."""
    title, kind = column(row, "title")[:100], column(row, "kind").lower()
    if not title or (kind and not any(w in kind for w in ("레시피", "요리", "recipe"))):
        return None
    ingredients, steps = column(row, "ingredients"), column(row, "steps")
    url = column(row, "url")
    body = f"{title}|{ingredients}|{steps}"
    return {
        "sheet_key": hashlib.sha256(body.encode()).hexdigest(),
        "title": title,
        "ingredients": ingredients[:1500],
        "steps": steps[:2000],
        "source_url": url if re.fullmatch(r"https?://[^\s<>\"]{1,500}", url) else "",
    }


def read_public(row: dict[str, str]) -> dict | None:
    """공공 레시피 DB 한 건. 시트 레시피와 같은 모양으로 바꾼다."""
    if not row.get("seq") or not row.get("title") or not row.get("ingredients"):
        return None
    return {
        "sheet_key": f"{PUBLIC}{row['seq']}",
        "title": row["title"][:100],
        "ingredients": row["ingredients"][:1500],
        "steps": row.get("steps", "")[:2000],
        "source_url": "",
    }


def extra_needed(ingredients: str, stock: dict[str, Stock]) -> int:
    """재료 글에서 재고에도 상비 재료에도 없는 것의 수. LLM 정리 전에 대충 세어 쉬운 것부터 고른다."""
    names = set()
    for part in re.split(r"[,\n]", ingredients):
        found = re.match(r"[●•·\-\s]*([가-힣]+)", part)
        if found:
            names.add(standard(found[1]))
    return len([n for n in names if n not in stock and n not in PANTRY | IGNORED])


def names_to_search(stock: dict[str, Stock]) -> list[str]:
    """공공 레시피 DB에 물어볼 재료. 다 쓴 것과 양념은 빼고, 최근에 확인한 것부터."""
    left = [
        s
        for s in stock.values()
        if s.level != "finished"
        and s.tracking != "pantry"
        and s.name not in PANTRY
        and not (s.quantity is not None and s.quantity <= 0)
    ]
    oldest = datetime.min.replace(tzinfo=SEOUL)
    left.sort(key=lambda s: (s.checked_at or oldest, s.name), reverse=True)
    return [s.name for s in left]


def have(
    need: Need, item: Stock | None, now: datetime, fresh_days: int, pantry_days: int
) -> Have:
    """이 재료가 충분한지. 모르면 unsure로 두고 사람에게 묻는다."""
    if item is None:
        return "unsure" if need.name in PANTRY else "no"
    if item.level == "finished":
        return "no"
    # "조금"이라고 답한 것은 옛 개수를 믿지 않고 아래 low 규칙을 탄다
    if item.tracking == "count" and item.quantity is not None and item.level != "low":
        if item.quantity <= 0:
            return "no"
        if need.quantity is None:
            return "yes"
        if need.unit == item.unit:
            return "yes" if item.quantity >= need.quantity else "no"
    age = now - item.checked_at if item.checked_at else None
    if age is not None and age < timedelta(hours=12):  # 방금 답했으면 또 묻지 않는다
        return "yes" if item.level == "enough" else "no"
    days = pantry_days if item.tracking == "pantry" else fresh_days
    if item.level == "enough" and age is not None and age < timedelta(days=days):
        # 개수로 세는데 단위가 다르면 지난번 답으로는 알 수 없다
        return "unsure" if item.tracking == "count" else "yes"
    return "unsure"


def fit(
    recipe: Recipe,
    stock: dict[str, Stock],
    now: datetime,
    fresh_days: int,
    pantry_days: int,
) -> Fit:
    found = Fit(recipe)
    for need in recipe.needs:
        if need.name in IGNORED:
            continue
        answer = have(need, stock.get(need.name), now, fresh_days, pantry_days)
        if answer == "no":
            found.missing.append(need)
        elif answer == "unsure":
            found.unsure.append(need.name)
    return found


def names_to_ask(fits: list[Fit], limit: int) -> list[str]:
    """만들 수도 있는 레시피에서 애매한 재료만 모은다. 살 것이 너무 많으면 묻지 않는다."""
    close = sorted(
        (f for f in fits if len(f.missing) <= limit),
        key=lambda f: (len(f.missing), len(f.unsure)),
    )
    names: list[str] = []
    for one in close[:5]:
        names += [name for name in one.unsure if name not in names]
    return names[:10]


def cookable(fits: list[Fit], limit: int) -> list[Fit]:
    """애매한 재료도 없는 것으로 보고, 살 것이 limit개 이하인 레시피만. 적은 것부터."""
    ready = [f for f in fits if len(f.missing) + len(f.unsure) <= limit]
    # 살 것이 같으면 내가 모은 시트 레시피가 먼저다
    return sorted(
        ready,
        key=lambda f: (len(f.missing) + len(f.unsure), f.recipe.public, f.recipe.title),
    )


def amount(quantity: float | None, unit: str) -> str:
    return "적당량" if quantity is None else f"{quantity:g}{unit}"
