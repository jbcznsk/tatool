#!/usr/bin/env bash
# Envia o índice (data/) e os PDFs (resources/tccs/) do seu computador para a VPS.
# Rode na raiz do repositório, depois de `tatool ingest`:
#   ./deploy/sync-data.sh deploy@IP-DA-VPS
# Incremental: só transfere o que mudou. Pare o `tatool serve` local antes de rodar.
set -euo pipefail

TARGET="${1:?uso: $0 usuario@host}"
APP_DIR=/srv/tatool
COMPOSE="docker compose -f $APP_DIR/deploy/docker-compose.yml"

[ -d data ] && [ -d resources/tccs ] || { echo "Rode na raiz do repositório, com data/ e resources/tccs/ prontos."; exit 1; }

echo "==> PDFs (o site continua no ar)"
rsync -az --info=progress2 --delete resources/tccs/ "$TARGET:$APP_DIR/resources/tccs/"

echo "==> Índice: parando o app, sincronizando e religando"
ssh "$TARGET" "$COMPOSE stop tatool"
rsync -az --info=progress2 --delete --exclude '.lock' data/ "$TARGET:$APP_DIR/data/"
ssh "$TARGET" "$COMPOSE start tatool"

echo "==> Feito. Confira com: ssh $TARGET 'docker logs --tail 20 tatool'"
