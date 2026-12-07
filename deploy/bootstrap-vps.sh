#!/usr/bin/env bash
# Prepara uma VPS Ubuntu "zerada" para rodar o TATool (e outros projetos depois).
# Rode UMA vez, como root, na VPS:
#   curl -fsSL https://raw.githubusercontent.com/jbcznsk/tatool/main/deploy/bootstrap-vps.sh | bash -s -- [dominio]
# Sem domínio, o site responde em http://<IP-da-VPS>.
# É seguro rodar de novo: cada passo checa se já foi feito.
set -euo pipefail

DOMAIN="${1:-}"
REPO_URL="https://github.com/jbcznsk/tatool.git"
BRANCH="${TATOOL_BRANCH:-main}"
APP_DIR=/srv/tatool
CADDY_DIR=/srv/caddy
DEPLOY_USER=deploy

[ "$(id -u)" -eq 0 ] || { echo "Rode como root (sudo -i)."; exit 1; }

echo "==> Pacotes básicos"
apt-get update -y
apt-get install -y ca-certificates curl git rsync

echo "==> Docker"
if ! command -v docker >/dev/null; then
  curl -fsSL https://get.docker.com | sh
fi
systemctl enable --now docker

echo "==> Swap de 2 GB (rede de segurança contra falta de memória)"
if ! swapon --show | grep -q .; then
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

echo "==> Usuário de deploy (uid 1000, o mesmo do container; dono dos projetos)"
EXISTING="$(getent passwd 1000 | cut -d: -f1 || true)"
if [ -n "$EXISTING" ]; then
  DEPLOY_USER="$EXISTING"   # ex.: 'ubuntu' nas imagens de nuvem
elif ! id "$DEPLOY_USER" >/dev/null 2>&1; then
  useradd -m -u 1000 -s /bin/bash "$DEPLOY_USER"
fi
echo "    usuário: $DEPLOY_USER"
usermod -aG docker "$DEPLOY_USER"
# Reaproveita as chaves SSH do root, se houver, para você conseguir entrar como deploy.
if [ -f /root/.ssh/authorized_keys ] && [ ! -f /home/$DEPLOY_USER/.ssh/authorized_keys ]; then
  install -d -m 700 -o "$DEPLOY_USER" -g "$DEPLOY_USER" /home/$DEPLOY_USER/.ssh
  install -m 600 -o "$DEPLOY_USER" -g "$DEPLOY_USER" /root/.ssh/authorized_keys /home/$DEPLOY_USER/.ssh/authorized_keys
fi

echo "==> Rede docker compartilhada 'web'"
docker network inspect web >/dev/null 2>&1 || docker network create web

echo "==> Código do TATool em $APP_DIR"
if [ ! -d "$APP_DIR/.git" ]; then
  git clone --branch "$BRANCH" "$REPO_URL" "$APP_DIR"
fi
mkdir -p "$APP_DIR/data" "$APP_DIR/resources/tccs"
chown -R "$DEPLOY_USER:$DEPLOY_USER" "$APP_DIR"

echo "==> Proxy Caddy em $CADDY_DIR"
mkdir -p "$CADDY_DIR/sites"
cp -n "$APP_DIR/deploy/caddy/docker-compose.yml" "$CADDY_DIR/docker-compose.yml"
cp -n "$APP_DIR/deploy/caddy/Caddyfile" "$CADDY_DIR/Caddyfile"
SITE="${DOMAIN:-:80}"
cat > "$CADDY_DIR/sites/tatool.caddy" <<EOF
$SITE {
	encode gzip
	reverse_proxy tatool:8000
}
EOF
chown -R "$DEPLOY_USER:$DEPLOY_USER" "$CADDY_DIR"

echo "==> Subindo o TATool (o primeiro build baixa torch e o modelo: alguns minutos)"
cd "$APP_DIR"
docker compose -f deploy/docker-compose.yml up -d --build

echo "==> Subindo o Caddy"
cd "$CADDY_DIR"
docker compose up -d
docker compose exec -T caddy caddy reload --config /etc/caddy/Caddyfile || true

IP="$(curl -fsS https://api.ipify.org || hostname -I | awk '{print $1}')"
cat <<EOF

Pronto. Próximos passos:
  1. No seu computador, envie os dados:  ./deploy/sync-data-linux.sh $DEPLOY_USER@$IP
     (no macOS: ./deploy/sync-data-mac.sh; porta SSH diferente da 22: veja deploy/README.md)
  2. Acesse: ${DOMAIN:+https://$DOMAIN}${DOMAIN:-http://$IP}
  (Sem os dados enviados, o site abre mas a busca não acha nada.)
EOF
