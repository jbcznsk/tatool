# TATool — Plano de Implementação

TATool (TCC Aggregation Tool): framework que transforma PDFs de TCCs em um acervo pesquisável por linguagem natural.
Fonte inicial: https://www.inf.ufpr.br/bcc/tcc/ (lista em `resources/lista_tccs.txt`, PDFs em `resources/tccs/bcc/`).

## STATUS (atualizado em 2026-11-28) — LEIA PRIMEIRO

**Estado:** versão 1 funcional (fases 0–6 feitas), código na branch `main`. Acervo: 496 TCCs indexados (306 UFPR BCC + 191 UFPR Data Science; 1 doc do BCC sem PDF: "Knock-knock whois there?...", falta baixar).

### Setup em um computador novo
PDFs, banco SQLite e índice Qdrant NÃO estão no git (`resources/tccs/`, `data/`). Para reproduzir:
```bash
curl -LsSf https://astral.sh/uv/install.sh | sh        # ou: pip install --user uv
uv venv --python 3.12 .venv                            # Python 3.14 não tem torch; usar 3.12
uv pip install --python .venv/bin/python -e '.[dev]' \
   --extra-index-url https://download.pytorch.org/whl/cpu --index-strategy unsafe-best-match
.venv/bin/tatool download -s ufpr_bcc                  # lê resources/lista_tccs.txt
.venv/bin/tatool download -s ufpr_datascience
.venv/bin/tatool ingest                                # LENTO: CPU. BCC ~80 min; Data Science bem menos. Incremental.
.venv/bin/tatool serve                                 # http://localhost:8000
.venv/bin/python -m pytest -q                          # 39 testes
```
Config por env/.env com prefixo `TATOOL_` (ver `src/tatool/config.py`). Admin: `TATOOL_ADMIN_TOKEN` habilita `/admin`.

### Comandos CLI
`tatool download -s <fonte> [-n N]`, `tatool ingest [-s fonte] [--force] [-n N]`, `tatool search "consulta" [-n 5] [--year] [-s fonte]`, `tatool serve [--host --port]`.

### Armadilhas conhecidas
- **Qdrant embutido só aceita 1 processo**: não rode `ingest` com `serve` ligado (erro "Storage folder ... already accessed"). Solução definitiva: servidor Qdrant (Docker) via `TATOOL_QDRANT_URL` (Fase 7).
- Não usar `pkill -f "tatool serve"` de dentro do shell do agente (mata o próprio comando); matar por PID.
- O acervo DSpace da UFPR (`acervodigital.ufpr.br`) tem certificado TLS inválido/expirado: a fonte `ufpr_datascience` usa `verify_tls=False` só para esse host (decisão do usuário). Nesse site, `citation_pdf_url` dá 404; o link `/xmlui/bitstream/handle/...` da página do item funciona.
- Trocar o modelo de embedding exige reindexar (`ModelMismatchError`). Modelo atual: `intfloat/multilingual-e5-small` (384 dim, prefixos query:/passage: automáticos).
- Ingestão de resumo: para fontes com metadados (DSpace/OAI), `DocRef.abstract/keywords` têm prioridade sobre o extraído do PDF. Extração do PDF achou resumo em 300/305 do BCC.

### Mapa do código (`src/tatool/`)
`models.py` (contratos: DocRef, ExtractedDoc, Chunk, SearchHit) · `sources/` (Source, registry, ufpr_bcc, ufpr_datascience) · `ingest/` (extract, chunk, pipeline) · `embeddings/` (st, fake) · `store/qdrant.py` · `metadata/repo.py` (SQLite) · `search/service.py` · `api/` (app, pages, admin, schemas) · `web/` (templates HTMX + CSS) · `runner.py` (download/ingest + `RealAdminRunner`, `create_default_app` usado por `serve`) · `cli.py`.
Para nova fonte: criar `sources/<nome>.py` com `name`, `local_dir`, `list_documents()`, `download()`; registrar em `sources/registry.py`; teste com `httpx.MockTransport` (ver `tests/test_ufpr_datascience.py`).

### Pendências / próximos passos (ordem sugerida)
1. Baixar o PDF faltante do BCC (`tatool download -s ufpr_bcc`) e reingerir.
2. Fase 4.2: avaliação da busca (`tests/eval/`, ~10 consultas com recall@10); busca híbrida (sparse/BM25) e reranker opcionais.
3. Mostrar autores (já em `DocRef.authors`, mas não persistidos no SQLite/UI) e "documentos semelhantes" revisados na UI.
4. Limpeza de arquivos legados: `src/main.py`, `src/download_ufpr_bcc.sh`, `src/tccs/` (1,4 GB de PDFs não versionados), `a`, `notes.md` — confirmar com o usuário antes de apagar.
5. Acelerar ingestão (GPU/batch maior/paralelismo) se o acervo crescer.
6. Fase 7: deploy na VPS HostGator (Ubuntu, 4 GB) preparado em `deploy/` (ver `deploy/README.md`) — falta rodar o bootstrap na VPS e validar. Decisão: ingestão local + `sync-data-linux.sh`/`sync-data-mac.sh`; VPS só serve, com Qdrant **embutido** (1 worker), não servidor. Caddy compartilhado em `/srv/caddy` para outros projetos. Restam: auth admin, storage de PDFs abstrato. Fase 8 (docs/README, logs).
7. Novas fontes (outros cursos/DSpace; o OAI-PMH do DSpace é o caminho preferido).

## Como usar este plano (agentes)
- Execute as fases em ordem; cada tarefa tem **Entrega** e **Critério de aceite**. Só avance quando o critério for cumprido.
- Marque `[x]` ao concluir. Faça commits pequenos por tarefa.
- Não commite PDFs, bancos vetoriais, `.env` nem modelos baixados (ver `.gitignore`). Este plano É versionado: atualize a seção STATUS ao fim de cada sessão.
- Mantenha a configuração (caminhos, modelo, URLs) em um único lugar (`src/tatool/config.py` + variáveis de ambiente), pensando na migração futura para VPS.

## Decisões de arquitetura
| Tema | Decisão |
|---|---|
| Linguagem | Python 3.11+, gerenciado com `uv` ou `venv` + `pyproject.toml` |
| Extração de PDF | `pymupdf` (já usado em `src/main.py`) |
| Embeddings | `sentence-transformers` multilíngue (ex.: `intfloat/multilingual-e5-base` ou `paraphrase-multilingual-MiniLM-L12-v2`); textos em português. Modelo atrás de uma interface `Embedder` |
| Banco vetorial | **Qdrant** (não usar Postgres/pgvector). Local: modo embutido (`path=`); VPS: servidor Qdrant via Docker. Mesmo cliente nos dois casos, só muda a config. Acessar via interface `VectorStore` |
| Backend | FastAPI |
| Frontend | Simples e completo: HTMX + Jinja2 servidos pelo próprio FastAPI (sem build de JS), ou SPA leve se necessário |
| Metadados | SQLite (local) → acesso via camada de repositório trocável por Postgres relacional na VPS (sem pgvector) |
| Fontes | Plugins que implementam a interface `Source` |

## Estrutura alvo
```
src/tatool/
  config.py
  sources/        # base.py (Source), ufpr_bcc.py, ...
  ingest/         # extract.py, chunk.py, pipeline.py
  embeddings/     # base.py (Embedder), st.py
  store/          # base.py (VectorStore), qdrant.py
  metadata/       # repo.py (SQLite)
  search/         # service.py (busca semântica + filtros + rerank opcional)
  api/            # app.py, routes/, schemas.py
  web/            # templates/, static/
  cli.py          # `tatool download|ingest|search|serve`
tests/
deploy/           # docker-compose, Caddy, scripts de VPS (Dockerfile na raiz)
```

## Fase 0 — Fundação
- [x] 0.1 Criar `pyproject.toml` (deps: pymupdf, sentence-transformers, qdrant-client, fastapi, uvicorn, jinja2, httpx, typer, pytest). **Aceite:** `pip install -e .` funciona.
- [x] 0.2 Criar pacote `src/tatool/` conforme estrutura e `config.py` (pydantic-settings; `DATA_DIR`, `PDF_DIR`, `QDRANT_PATH|URL`, `EMBED_MODEL`). **Aceite:** config lida de env/`.env`.
- [x] 0.3 Migrar `src/main.py` (extração de resumo) para `ingest/extract.py` e `src/download_ufpr_bcc.sh` para `sources/ufpr_bcc.py`; remover os antigos. **Aceite:** testes equivalentes passam.
- [ ] 0.4 Configurar `pytest` e CI mínimo (lint `ruff`). **Aceite:** `pytest` roda.

## Fase 1 — Módulo de downloads
- [x] 1.1 Definir `Source` (`list_documents() -> Iterable[DocRef]`, `download(DocRef, dest) -> Path`) e `DocRef` (id estável, título, ano, url, fonte).
- [x] 1.2 Implementar `UfprBccSource`: parsear a página do BCC (ou ler `resources/lista_tccs.txt`), extrair ano/título do nome do arquivo (`"2016 Título.pdf"`), baixar com `httpx`, retries, rate limit, idempotente (pula existentes, valida PDF pelo header `%PDF`). **Aceite:** reexecutar não rebaixa; teste com HTTP mockado.
- [x] 1.3 Registro de fontes (`sources/registry.py`) para adicionar novas fontes sem mexer no núcleo. **Aceite:** `tatool download --source ufpr_bcc`.

## Fase 2 — Extração e chunking
- [x] 2.1 Extrair texto completo por página (`pymupdf`), com tratamento de PDFs corrompidos/escaneados (log + marcar `status=failed`; OCR fica como melhoria futura).
- [x] 2.2 Extrair metadados: título, ano, autor (se possível), **resumo** e palavras-chave (lógica de `extrair_resumo` de `main.py`, tolerando "RESUMO"/"Resumo" fora da 1ª linha e ausência).
- [x] 2.3 Chunking: ~300–500 tokens com sobreposição ~50, preservando nº da página e seção quando possível; chunk especial `type=abstract`. **Aceite:** testes unitários com PDFs de amostra de `resources/tccs/bcc`.

## Fase 3 — Vetorização e armazenamento
- [x] 3.1 `Embedder` + implementação sentence-transformers (batch, cache do modelo, prefixos `query:`/`passage:` se E5). **Aceite:** dimensão e determinismo testados.
- [x] 3.2 `VectorStore` + `QdrantStore`: coleção com payload (`doc_id`, `title`, `year`, `source`, `page`, `type`, `text`) e índices de payload em `year`/`source`. **Aceite:** upsert idempotente por id determinístico (hash de `doc_id+chunk_idx`).
- [x] 3.3 Repositório SQLite de documentos (`doc_id`, caminho, hash do PDF, status, timestamps) para ingestão incremental. **Aceite:** só processa PDFs novos/alterados.
- [x] 3.4 `pipeline.py` + CLI `tatool ingest` com barra de progresso. **Aceite:** ingere todo `resources/tccs/bcc` e é re-executável sem duplicar.

## Fase 4 — Busca
- [x] 4.1 `search/service.py`: query em linguagem natural → embedding → top-K chunks → **agrupar por documento** (melhor score, trechos de evidência, página). Filtros por ano/fonte.
- [~] 4.2 Busca híbrida (feita: vetor esparso BM25 + RRF, modos hibrida/semantica/palavras; falta o conjunto de avaliação e o reranker) — Busca híbrida opcional (BM25/sparse do Qdrant) e reranker (cross-encoder) atrás de flag. **Aceite:** conjunto de ~10 consultas de avaliação em `tests/eval/` (ex.: "TCC que usa redes neurais convolucionais para classificar imagens") com resultado esperado e métrica recall@10 registrada.
- [x] 4.3 CLI `tatool search "consulta"`.

## Fase 5 — API
- [x] 5.1 FastAPI: `GET /api/search?q=&year=&source=&limit=`, `GET /api/documents/{id}`, `GET /api/documents/{id}/pdf`, `GET /api/sources`, `GET /health`. Schemas Pydantic.
- [x] 5.2 Jobs administrativos (`POST /api/admin/download`, `/ingest`) em background com status. **Aceite:** testes com `TestClient`.

## Fase 6 — Frontend
- [x] 6.1 Página de busca: campo em linguagem natural, filtros (ano, fonte), resultados com título, ano, trecho destacado, link para PDF.
- [x] 6.2 Página de documento (resumo, palavras-chave, trechos, PDF embutido) e "documentos semelhantes".
- [x] 6.3 Página admin: fontes, estatísticas do acervo, disparar download/ingestão. Responsivo e acessível. **Aceite:** fluxo completo manual: buscar → abrir TCC → abrir PDF.

## Fase 7 — Portabilidade para VPS
- [x] 7.1 `Dockerfile` + `deploy/docker-compose.yml` (app + volumes de dados). Qdrant embutido na VPS (só leitura de buscas; ingestão é local), servidor Qdrant fica para quando houver ingestão remota.
- [~] 7.2 Reverse proxy Caddy com HTTPS (`deploy/caddy/`, compartilhado entre projetos) feito; falta auth/CORS (admin segue desligado sem `TATOOL_ADMIN_TOKEN`).
- [ ] 7.3 Storage de PDFs abstraído (disco local → S3 compatível, opcional); metadados migráveis para Postgres (sem pgvector).
- [~] 7.4 Documentar deploy (`deploy/README.md` feito; falta backup) e backup/restauração no `README.md`. **Aceite:** subir tudo com `docker compose up` do zero e buscar.

## Fase 8 — Qualidade e documentação
- [ ] 8.1 Cobertura de testes dos módulos centrais; logs estruturados.
- [ ] 8.2 README com instalação, uso da CLI, adicionar nova fonte, arquitetura.

## Riscos / notas
- PDFs escaneados sem texto: detectar e sinalizar; OCR (ocrmypdf/tesseract) como extensão.
- Direitos autorais: respeitar termos das fontes; não redistribuir PDFs fora do uso do projeto.
- Trocar modelo de embedding exige reindexar: guardar nome/dimensão do modelo na coleção e validar na inicialização.
