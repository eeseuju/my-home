"""탐지견 매물 읽기(extract) Phoenix 평가 스크립트.

가상 매물 20건만 쓰고 DB·캘린더·Todoist·Discord는 부르지 않는다.
실행 예 (my-home-eval에서, pyproject.toml 변경 없음):
  uv run --locked --with arize-phoenix-client python evals/dog_eval.py
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from phoenix.client import Client
from phoenix.client.experiments import run_experiment
from requests import Session

from globee.adapters.llm import OpenAILLM
from globee.agents.dog import INSTRUCTIONS
from globee.agents.dog.rules import check_info, hide_phones, keep_grounded
from globee.agents.dog.schema import ListingInfo

MAX_LLM_CALLS = 25
DATASET_NAME = "dog-extract-synthetic-20"
DEFAULT_PHOENIX_URL = "http://localhost:6006"
DATA_PATH = Path(__file__).with_name("dog_listings.json")
FIELDS = (
    "address",
    "deposit_manwon",
    "monthly_rent_manwon",
    "area_m2",
    "floor",
    "house_type",
    "building_name",
)


def _load_llm_env() -> tuple[str, str]:
    """환경변수 또는 ../my-home/.env에서 LLM_API_KEY, LLM_MODEL만 읽는다."""
    api_key = os.environ.get("LLM_API_KEY")
    model = os.environ.get("LLM_MODEL")
    if api_key and model:
        return api_key, model

    for candidate in (
        Path(".env"),
        Path(__file__).resolve().parents[2] / "my-home" / ".env",
    ):
        if not candidate.is_file():
            continue
        for raw in candidate.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k == "LLM_API_KEY" and not api_key:
                api_key = v
            elif k == "LLM_MODEL" and not model:
                model = v
        if api_key and model:
            break

    if not api_key or not model:
        raise RuntimeError("LLM_API_KEY / LLM_MODEL을 찾지 못했습니다.")
    return api_key, model


class _CountingSession(Session):
    """실제 LLM HTTP 호출 수를 세고 MAX_LLM_CALLS를 넘지 못하게 막는다."""

    def __init__(self, limit: int) -> None:
        super().__init__()
        self.limit = limit
        self.calls = 0

    def post(self, url: str, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        if not url.startswith("https://api.openai.com/v1/responses"):
            raise RuntimeError(f"허용되지 않은 URL: {url}")
        if self.calls >= self.limit:
            raise RuntimeError(f"LLM 호출 한도({self.limit}회) 초과 중단")
        self.calls += 1
        return super().post(url, *args, **kwargs)


def _norm_str(val: Any) -> str | None:
    if val is None:
        return None
    s = re.sub(r"\s+", " ", str(val)).strip().strip(",.")
    return s or None


def _field_match(field: str, expected: Any, actual: Any) -> bool:
    if field == "area_m2":
        if expected is None or actual is None:
            return expected is None and actual is None
        return abs(float(expected) - float(actual)) <= 0.5
    if field in ("address", "building_name"):
        return _norm_str(expected) == _norm_str(actual)
    if field == "house_type":
        if expected == "모름" and actual in ("모름", None):
            return True
        return expected == actual
    return expected == actual


def _make_evaluator(field: str):
    def _eval(expected: dict[str, Any], output: dict[str, Any]) -> float:
        return (
            1.0 if _field_match(field, expected.get(field), output.get(field)) else 0.0
        )

    _eval.__name__ = f"{field}_ok"
    return _eval


def all_fields_ok(expected: dict[str, Any], output: dict[str, Any]) -> float:
    return (
        1.0
        if all(_field_match(f, expected.get(f), output.get(f)) for f in FIELDS)
        else 0.0
    )


def main() -> None:
    rows = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    api_key, model = _load_llm_env()
    phoenix_url = os.environ.get("PHOENIX_URL", DEFAULT_PHOENIX_URL)

    # DB/캘린더/Todoist/Discord는 건드리지 않고 OpenAILLM만 직접 쓴다
    http = _CountingSession(MAX_LLM_CALLS)
    llm = OpenAILLM(session=http, api_key=api_key, model=model)

    client = Client(base_url=phoenix_url)
    existing = {d["name"]: d for d in client.datasets.list()}
    if DATASET_NAME in existing:
        dataset = client.datasets.get_dataset(dataset=DATASET_NAME)
    else:
        dataset = client.datasets.create_dataset(
            name=DATASET_NAME,
            dataset_description="탐지견 매물 읽기 평가용 가상 매물 20건 (실제 주소·사람 없음)",
            inputs=[
                {"id": r["id"], "text": r["text"], "note": r["note"]} for r in rows
            ],
            outputs=[r["expected"] for r in rows],
        )

    recorded: list[tuple[str, dict[str, Any], dict[str, Any]]] = []

    def task(input: dict[str, Any]) -> dict[str, Any]:
        text = hide_phones(input["text"])
        raw = llm.extract(
            INSTRUCTIONS,
            text,
            ListingInfo,
            check=lambda read: check_info(text, read),
        )
        info = keep_grounded(text, raw)
        out = info.model_dump()
        recorded.append((input["id"], raw.model_dump(), out))
        return out

    evaluators = {f"{f}_ok": _make_evaluator(f) for f in FIELDS}
    evaluators["all_fields_ok"] = all_fields_ok
    exp = run_experiment(
        dataset=dataset,
        task=task,
        evaluators=evaluators,
        experiment_name=f"dog-extract-{model}",
        experiment_description="탐지견 INSTRUCTIONS + check_info + keep_grounded (가상 20건)",
        experiment_metadata={"model": model, "count": len(rows)},
        retries=0,
        print_summary=False,
        client=client,
    )

    # 항목별 정확도와 틀린 예 집계
    exp_by_id = {r["id"]: r["expected"] for r in rows}
    hits = {f: 0 for f in (*FIELDS, "all")}
    mistakes: list[str] = []
    n = len(recorded)

    for case_id, raw_out, out in sorted(recorded, key=lambda x: x[0]):
        expected = exp_by_id[case_id]
        row_ok = True
        for f in FIELDS:
            ev, av = expected.get(f), out.get(f)
            if _field_match(f, ev, av):
                hits[f] += 1
            else:
                row_ok = False
                rv = raw_out.get(f)
                tag = f" (LLM원값={rv!r})" if rv != av else ""
                mistakes.append(f"{case_id} {f}: 정답={ev!r} 실제={av!r}{tag}")
        if row_ok:
            hits["all"] += 1

    print(f"MODEL={model} CALLS={http.calls}/{MAX_LLM_CALLS} N={n}")
    for f in (*FIELDS, "all"):
        pct = hits[f] / n * 100 if n else 0.0
        print(f"ACC {f}: {hits[f]}/{n} ({pct:.1f}%)")
    print(f"MISTAKES_COUNT={len(mistakes)}")
    for m in mistakes:
        print(f"MISTAKE {m}")
    print(f"PHOENIX_DATASET={dataset.name}")
    print(f"PHOENIX_EXP_ID={exp['experiment_id']}")
    print(
        f"PHOENIX_URL={client.experiments.get_experiment_url(dataset_id=dataset.id, experiment_id=exp['experiment_id'])}"
    )


if __name__ == "__main__":
    main()
