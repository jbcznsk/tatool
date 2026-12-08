#!/usr/bin/env bash
# Atualiza o TATool na VPS e reconstrói o container.
#
#   update.sh                  produção: main em /srv/tatool (tatool.jbcznsk.com)
#   update.sh teste <branch>   teste: qualquer branch em /srv/tatool-teste (teste.tatool.jbcznsk.com)
#
# Usado pelo deploy automático (GitHub Actions) ou à mão. A chave do GitHub fica presa a este
# script (command="...",restrict); nesse caso os argumentos chegam em $SSH_ORIGINAL_COMMAND.
set -euo pipefail

PROD_DIR=/srv/tatool
TESTE_DIR=/srv/tatool-teste
REPO_URL=https://github.com/jbcznsk/tatool.git

if [ $# -eq 0 ] && [ -n "${SSH_ORIGINAL_COMMAND:-}" ]; then
  # Só aceita "…update.sh teste <branch>"; qualquer outra coisa vira deploy de produção.
  re='update\.sh[[:space:]]+teste[[:space:]]+([^[:space:]]+)'
  if [[ "$SSH_ORIGINAL_COMMAND" =~ $re ]]; then
    set -- teste "${BASH_REMATCH[1]}"
  fi
fi

env_name="${1:-producao}"
case "$env_name" in
  producao)
    cd "$PROD_DIR"
    git pull --ff-only
    ;;
  teste)
    branch="${2:?uso: update.sh teste <branch>}"
    if ! [[ "$branch" =~ ^[A-Za-z0-9][A-Za-z0-9._/-]*$ ]] || [[ "$branch" == *..* ]]; then
      echo "Nome de branch inválido: $branch" >&2
      exit 2
    fi
    [ -d "$TESTE_DIR" ] || { echo "Crie $TESTE_DIR (dono: deploy) antes; veja deploy/README.md." >&2; exit 1; }
    [ -d "$TESTE_DIR/.git" ] || git clone -q "$REPO_URL" "$TESTE_DIR"
    cd "$TESTE_DIR"
    git fetch -q --prune origin
    git checkout -q -B teste "origin/$branch"
    # Projeto e container próprios, para não tocar na produção (lido pelo docker compose).
    printf 'COMPOSE_PROJECT_NAME=tatool-teste\nTATOOL_CONTAINER=tatool-teste\n' >deploy/.env
    mkdir -p data resources/tccs
    echo "Teste agora em: $branch ($(git rev-parse --short HEAD))"
    ;;
  *)
    echo "Ambiente desconhecido: $env_name (use producao ou teste)" >&2
    exit 2
    ;;
esac

docker compose -f deploy/docker-compose.yml up -d --build
docker image prune -f >/dev/null
docker compose -f deploy/docker-compose.yml ps
