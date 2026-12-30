#!/usr/bin/env bash
# 내 컴퓨터(Git Bash)에서 지금 커밋을 서버에 올린다:
#   bash infra/deploy/deploy-from-pc.sh <서버 IP> <.pem 경로> [도메인]
# 인자 대신 GLOBEE_SERVER, GLOBEE_KEY, GLOBEE_DOMAIN 환경변수도 된다. 주소와 키 경로는 저장소에 적지 않는다.
set -euo pipefail

usage="사용법: bash infra/deploy/deploy-from-pc.sh <서버 IP> <.pem 경로> [도메인]"
server="${1:-${GLOBEE_SERVER:?$usage}}"
key="${2:-${GLOBEE_KEY:?$usage}}"
host="${server#*@}"
[[ "$server" == *@* ]] || server="ubuntu@$server"
domain="${3:-${GLOBEE_DOMAIN:-}}"
if [ -z "$domain" ]; then
  [[ "$host" =~ ^[0-9]+(\.[0-9]+){3}$ ]] || { echo "IP가 아니면 도메인도 적어 주세요"; exit 1; }
  domain="${host//./-}.sslip.io"
fi
[[ "$domain" =~ ^[A-Za-z0-9.-]+$ ]] || { echo "도메인 모양이 아니에요"; exit 1; }
# 처음 접속 때 지문을 확인해 known_hosts에 넣은 서버에만 붙는다
opts=(-i "$key" -o StrictHostKeyChecking=yes)

cd "$(dirname "$0")/../.."
changes="$(git status --porcelain)"
if [ -n "$changes" ]; then
  echo "커밋 안 한 것이 있어 멈춰요:"
  echo "$changes"
  exit 1
fi
echo "배포할 커밋: $(git log -1 --format='%h %s') ($(git rev-parse --abbrev-ref HEAD))"

tmp="$(mktemp -d)"
sent=""
cleanup() {
  rm -rf "$tmp"
  # 중간에 실패해도 서버 홈에 보낸 파일을 남기지 않는다
  [ -z "$sent" ] || ssh "${opts[@]}" "$server" "rm -f globee.bundle globee-update.sh" ||
    echo "서버 홈의 globee.bundle, globee-update.sh를 지우지 못했어요. 직접 지워 주세요"
}
trap cleanup EXIT
git bundle create -q "$tmp/globee.bundle" HEAD
# 서버에 있는 옛 것 대신 지금 커밋의 update.sh를 함께 보낸다
git show HEAD:infra/deploy/update.sh > "$tmp/globee-update.sh"
sent=1
scp "${opts[@]}" "$tmp/globee.bundle" "$tmp/globee-update.sh" "$server:"
ssh "${opts[@]}" "$server" "sudo bash globee-update.sh globee.bundle HEAD"

# 토큰 없이 물으면 401이어야 서버와 로그인 검사가 살아 있는 것이다
code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 --retry 5 --retry-delay 3 --retry-all-errors "https://$domain/workspaces" || true)"
[ "$code" = 401 ] || { echo "확인 실패: https://$domain/workspaces 응답 $code (401이어야 해요)"; exit 1; }
echo "배포 끝: https://$domain"
