"""터미널에서 동네 시세 보기: python -m globee.agents.dog 천호동 빌라"""

import sys

from globee.agents.dog import DogAgent, DogConfig
from globee.core.contract import PlatformContext
from globee.core.errors import InvalidInput


def show(result: dict) -> None:
    if result["status"] == "choose":
        print(result["message"])
        for candidate in result["candidates"]:
            print("  ", candidate)
        return
    print(f"{result['dong']} {result['house_type']} ({result['period']} 신고분)")
    for title, side in (("매매", result["sale"]), ("전세", result["jeonse"])):
        per = "-" if side["per_m2"] is None else f"{side['per_m2']:,}만 원"
        print(f"\n{title} {side['count']}건 · ㎡당 가운데 값 {per}")
        for r in side["recent"]:
            floor = "" if r["floor"] is None else f" {r['floor']}층"
            print(
                f"   {r['month']}  {r['dong']} {r['area']:g}㎡{floor}  {r['amount']:,}만 원"
            )
    print(f"\n전세가율: {result['ratio_text']}")
    for notice in result["notices"]:
        print("※", notice)


def main(words: list[str]) -> None:
    if len(words) < 2:
        sys.exit("사용법: python -m globee.agents.dog [지역] 동이름 집종류")
    query = {"dong": " ".join(words[:-1]), "house_type": words[-1]}
    try:
        show(DogAgent().view(PlatformContext("", "", DogConfig()), query))
    except InvalidInput as error:
        sys.exit(str(error))
    # 오류 원문에는 키나 주소가 있을 수 있어 종류만 보여 준다
    except KeyError:
        sys.exit(
            "설정이 없어요. .env의 DATA_GO_KR_SERVICE_KEY, JUSO_CONFM_KEY,"
            " DATABASE_URL을 확인해 주세요."
        )
    except Exception as error:
        sys.exit(f"지금은 조회하지 못했어요. ({type(error).__name__})")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    sys.stderr.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    main(sys.argv[1:])
