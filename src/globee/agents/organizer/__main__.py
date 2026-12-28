"""음식관광 DB의 서울 식당을 새로 받아 저장한다. 몇 달에 한 번이면 된다.

uv run --env-file .env python -m globee.agents.organizer
"""

import sys

from globee.adapters.food_tourism import HOURS, MENUS, RESTAURANTS, open_food_tourism
from globee.agents.organizer import places, store
from globee.core.db import transaction
from globee.core.errors import LookupUnavailable


def main() -> None:
    try:
        api = open_food_tourism()
        print("음식관광 DB를 받는 중이에요. 10분쯤 걸려요")
        found, landmarks = places.build(
            api.rows(RESTAURANTS), api.rows(HOURS), api.rows(MENUS)
        )
    except LookupUnavailable as error:
        sys.exit(f"받지 못했어요. 저장해 둔 식당은 그대로예요: {error}")
    if not found:
        sys.exit("가격이 있는 식당이 없어요. 저장해 둔 식당은 그대로예요")
    with transaction() as session:
        store.replace_places(session, found, landmarks)
    print(f"식당 {len(found):,}곳, 역과 명소 {len(landmarks):,}곳을 저장했어요")


if __name__ == "__main__":
    main()
