#!/usr/bin/env bash
# Atualiza o código do TATool na VPS e reconstrói o container.
# Usado pelo deploy automático (GitHub Actions) ou à mão: /srv/tatool/deploy/update.sh
set -euo pipefail
cd /srv/tatool
git pull --ff-only
docker compose -f deploy/docker-compose.yml up -d --build
docker image prune -f >/dev/null
docker compose -f deploy/docker-compose.yml ps
