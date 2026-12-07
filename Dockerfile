# Imagem de produção do TATool (só serve buscas; a ingestão roda localmente).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/opt/hf

WORKDIR /app
RUN useradd -m -u 1000 app && mkdir -p /opt/hf && chown app /opt/hf

# torch CPU primeiro (evita baixar a versão com CUDA, que tem vários GB)
RUN pip install --index-url https://download.pytorch.org/whl/cpu torch

COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install .

# Baixa o modelo de embeddings no build para não depender da internet em runtime.
ARG EMBED_MODEL=intfloat/multilingual-e5-small
USER app
RUN python -c "from sentence_transformers import SentenceTransformer as S; S('${EMBED_MODEL}', device='cpu')"
USER root

COPY resources/lista_tccs.txt resources/lista_tccs.txt
RUN mkdir -p data resources/tccs && chown -R app /app

USER app
ENV HF_HUB_OFFLINE=1 \
    TATOOL_EMBED_MODEL=${EMBED_MODEL}
EXPOSE 8000

# 1 worker: o Qdrant embutido só aceita um processo abrindo a pasta de dados.
CMD ["uvicorn", "tatool.runner:create_default_app", "--factory", \
     "--host", "0.0.0.0", "--port", "8000", "--workers", "1", \
     "--proxy-headers", "--forwarded-allow-ips", "*"]
