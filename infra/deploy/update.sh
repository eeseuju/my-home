#!/usr/bin/env bash
# 새 코드를 받아 켠다: sudo bash update.sh <globee.bundle> [브랜치]
set -euo pipefail

bundle="${1:?보낸 bundle 파일을 적어 주세요}"
branch="${2:-feat/web-supabase-login}"
app=/opt/globee/app

# globee 사용자는 ubuntu의 홈을 못 읽어서 복사해 준다
install -o globee -g globee -m 600 "$bundle" /opt/globee/globee.bundle
as_globee() { runuser -u globee -- env HOME=/opt/globee "$@"; }

[ -d "$app/.git" ] || as_globee git init -q "$app"
as_globee git -C "$app" fetch -q /opt/globee/globee.bundle "$branch"
rm -f /opt/globee/globee.bundle "$bundle"  # 받았으면 코드 묶음을 남기지 않는다
as_globee git -C "$app" checkout -q -f --detach FETCH_HEAD
as_globee sh -c "cd $app && uv sync --locked --no-dev"

# 서버와 같은 방식으로 설정을 읽혀 파이썬을 돌린다. DATABASE_URL은 화면에 찍지 않는다
with_env() {
  systemd-run --quiet --wait --pipe -p User=globee -p WorkingDirectory="$app" \
    -p EnvironmentFile=/etc/globee/globee.env "$app/.venv/bin/python" "$@"
}
with_env -m globee.core.db
# 새 SQL로 생긴 표까지 모두 잠근다(RLS). 실패하면 여기서 멈추고 서버를 다시 켜지 않는다
with_env -c '
from pathlib import Path
from globee.core.db import engine
sql = Path("infra/deploy/lock-tables.sql").read_text(encoding="utf-8")
with engine().begin() as conn:
    conn.exec_driver_sql(sql, execution_options={"no_parameters": True})
print("표 잠금(RLS) 적용")
'

systemctl restart globee
sleep 5
systemctl --no-pager --lines=15 status globee
