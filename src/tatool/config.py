from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TATOOL_", env_file=".env", extra="ignore")

    data_dir: Path = Path("data")
    pdf_dir: Path = Path("resources/tccs")
    source_list_file: Path = Path("resources/lista_tccs.txt")
    sqlite_path: Path = Path("data/tatool.db")
    qdrant_path: Path | None = Path("data/qdrant")  # modo embutido
    qdrant_url: str | None = None  # se definido, usa servidor (VPS)
    qdrant_collection: str = "tatool_chunks"
    embed_model: str = "intfloat/multilingual-e5-small"
    embed_device: str = "auto"  # auto (cuda > mps > cpu), cpu, mps, cuda...
    chunk_tokens: int = 400
    chunk_overlap: int = 50
    admin_token: str | None = None
    # Endereço público do site (ex.: https://tatool.exemplo.br): vira o link de cada TCC nas
    # respostas do servidor MCP. Sem ele, as respostas vêm sem link.
    public_url: str | None = None


def get_settings() -> Settings:
    return Settings()
