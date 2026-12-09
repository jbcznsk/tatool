#!/usr/bin/env bash
# Envia o índice (data/) e os PDFs (resources/tccs/) do seu computador para a VPS. Versão macOS.
# Rode na raiz do repositório, depois de `tatool ingest`:
#   ./deploy/sync-data-mac.sh deploy@IP-DA-VPS      (ou um Host do ~/.ssh/config, ex.: tatool)
#   ./deploy/sync-data-mac.sh tatool teste           (envia para o ambiente de teste)
# Índice local fora de data/ (ex.: acervo de teste)? Use DADOS=data-teste ./deploy/... tatool teste
# SSH em porta diferente da 22? Configure no ~/.ssh/config (Host, HostName, Port, User).
# Incremental: só transfere o que mudou. Pare o `tatool serve` local antes de rodar.
# O rsync do macOS (openrsync) não aceita --info=progress2; aqui o progresso é por arquivo.
set -euo pipefail

TARGET="${1:?uso: $0 usuario@host [producao|teste]}"
case "${2:-producao}" in
  producao) APP_DIR=/srv/tatool; CONTAINER=tatool ;;
  teste) APP_DIR=/srv/tatool-teste; CONTAINER=tatool-teste ;;
  *) echo "Ambiente desconhecido: $2 (use producao ou teste)"; exit 1 ;;
esac
COMPOSE="docker compose -f $APP_DIR/deploy/docker-compose.yml"
DADOS="${DADOS:-data}"
RSYNC=(rsync -az --delete --progress)

[ -d "$DADOS" ] && [ -d resources/tccs ] || { echo "Rode na raiz do repositório, com $DADOS/ e resources/tccs/ prontos."; exit 1; }

echo "==> Destino: $TARGET:$APP_DIR"
echo "==> PDFs (o site continua no ar)"
"${RSYNC[@]}" resources/tccs/ "$TARGET:$APP_DIR/resources/tccs/"

echo "==> Índice: parando o app, sincronizando e religando"
ssh "$TARGET" "$COMPOSE stop tatool"
"${RSYNC[@]}" --exclude '.lock' "$DADOS/" "$TARGET:$APP_DIR/data/"
ssh "$TARGET" "$COMPOSE start tatool"

echo "==> Feito. Confira com: ssh $TARGET 'docker logs --tail 20 $CONTAINER'"
