# Parte comum de sync-data-linux.sh e sync-data-mac.sh (não rode direto).
# Espera: TARGET, APP_DIR, CONTAINER, DADOS e RSYNC_PROGRESS (opção de progresso do rsync).
set -euo pipefail

COMPOSE="docker compose -f $APP_DIR/deploy/docker-compose.yml"
TATOOL="${TATOOL:-.venv/bin/tatool}"
LPORT="${LPORT:-16333}"  # porta local do túnel até o Qdrant da VPS

[ -f "$DADOS/tatool.db" ] && [ -d "$DADOS/qdrant" ] && [ -d resources/tccs ] ||
  { echo "Rode na raiz do repositório, com $DADOS/tatool.db, $DADOS/qdrant e resources/tccs/ prontos."; exit 1; }
[ -x "$TATOOL" ] || TATOOL="$(command -v tatool)" || { echo "tatool não encontrado (crie a .venv)."; exit 1; }

echo "==> Destino: $TARGET:$APP_DIR"
echo "==> PDFs (o site continua no ar)"
rsync -az --delete "$RSYNC_PROGRESS" resources/tccs/ "$TARGET:$APP_DIR/resources/tccs/"

echo "==> Índice: envio incremental para o Qdrant da VPS (o site continua no ar)"
ssh "$TARGET" "$COMPOSE up -d qdrant" ||
  { echo "O ambiente $APP_DIR ainda não tem o serviço qdrant: publique a branch nova antes."; exit 1; }
QIP="$(ssh "$TARGET" "docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' $CONTAINER-qdrant")"
SOCK="${TMPDIR:-/tmp}/tatool-tunel-$$"
ssh -M -S "$SOCK" -fN -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -L "$LPORT:$QIP:6333" "$TARGET"
trap 'ssh -S "$SOCK" -O exit "$TARGET" 2>/dev/null || true' EXIT
for _ in $(seq 30); do  # o Qdrant leva alguns segundos para abrir na primeira vez
  curl -fs "http://127.0.0.1:$LPORT/readyz" >/dev/null && break
  sleep 1
done
TATOOL_SQLITE_PATH="$DADOS/tatool.db" TATOOL_QDRANT_PATH="$DADOS/qdrant" \
  "$TATOOL" push-index --url "http://127.0.0.1:$LPORT"

echo "==> Banco (SQLite) e reinício rápido do app"
rsync -az "$RSYNC_PROGRESS" "$DADOS/tatool.db" "$TARGET:$APP_DIR/data/tatool.db"
ssh "$TARGET" "$COMPOSE restart tatool"

echo "==> Feito. Confira com: ssh $TARGET 'docker logs --tail 20 $CONTAINER'"
