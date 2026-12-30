#!/usr/bin/env bash
# Ubuntu 24.04 서버에서 처음 한 번: sudo bash setup.sh <도메인>
set -euo pipefail

domain="${1:?도메인을 적어 주세요. 예: 1-2-3-4.sslip.io}"
[[ "$domain" =~ ^[A-Za-z0-9.-]+$ ]] || { echo "도메인 모양이 아니에요"; exit 1; }
here="$(cd "$(dirname "$0")" && pwd)"

apt-get update
apt-get install -y git curl debian-keyring debian-archive-keyring apt-transport-https

# Caddy 공식 안내의 apt 설치 순서 (https://caddyserver.com/docs/install)
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --batch --yes --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' > /etc/apt/sources.list.d/caddy-stable.list
chmod o+r /usr/share/keyrings/caddy-stable-archive-keyring.gpg /etc/apt/sources.list.d/caddy-stable.list
apt-get update
apt-get install -y caddy

# uv 공식 설치 파일을 버전을 정해 받는다. 모두가 쓰는 자리에 둔다
# (https://docs.astral.sh/uv/getting-started/installation/)
curl -LsSf https://astral.sh/uv/0.13.9/install.sh | env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh

id globee >/dev/null 2>&1 || useradd --system --create-home --home-dir /opt/globee --shell /usr/sbin/nologin globee
chmod 755 /opt/globee
install -d -o root -g globee -m 750 /etc/globee
[ -f /etc/globee/globee.env ] || install -m 600 "$here/env.template" /etc/globee/globee.env

install -m 644 "$here/globee.service" /etc/systemd/system/globee.service
sed "s/__DOMAIN__/$domain/" "$here/Caddyfile" > /etc/caddy/Caddyfile
systemctl daemon-reload
systemctl enable globee caddy
systemctl restart caddy

echo "끝. /etc/globee/globee.env를 채우고 /etc/globee/sa.json을 둔 뒤 update.sh를 실행하세요."
