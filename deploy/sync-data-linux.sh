#!/usr/bin/env bash
# Envia o índice, o banco (data/) e os PDFs (resources/tccs/) do seu computador para a VPS. Versão Linux.
# Rode na raiz do repositório, depois de `tatool ingest`:
#   ./deploy/sync-data-linux.sh deploy@IP-DA-VPS      (ou um Host do ~/.ssh/config, ex.: tatool)
#   ./deploy/sync-data-linux.sh tatool teste          (envia para o ambiente de teste)
# Índice local fora de data/ (ex.: acervo de teste)? Use DADOS=data-teste ./deploy/... tatool teste
# SSH em porta diferente da 22? Configure no ~/.ssh/config (Host, HostName, Port, User).
# Incremental: só transfere o que mudou; o índice vai para o Qdrant da VPS por túnel SSH e o
# site fica no ar (só reinicia no fim, em segundos). Pare o `tatool serve` local antes de rodar.
set -euo pipefail

TARGET="${1:?uso: $0 usuario@host [producao|teste]}"
case "${2:-producao}" in
  producao) APP_DIR=/srv/tatool; CONTAINER=tatool ;;
  teste) APP_DIR=/srv/tatool-teste; CONTAINER=tatool-teste ;;
  *) echo "Ambiente desconhecido: $2 (use producao ou teste)"; exit 1 ;;
esac
DADOS="${DADOS:-data}"
RSYNC_PROGRESS="--info=progress2"

# shellcheck source=deploy/sync-lib.sh
source "$(dirname "$0")/sync-lib.sh"
