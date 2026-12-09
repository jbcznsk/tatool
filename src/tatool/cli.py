import typer

from tatool.config import get_settings
from tatool.sources.registry import list_sources

app = typer.Typer(help="TATool - TCC Aggregation Tool", no_args_is_help=True)


@app.callback()
def main() -> None:
    """TATool."""


@app.command()
def download(
    source: str = typer.Option("ufpr_bcc", "--source", "-s", help="Fonte de documentos"),
    limit: int | None = typer.Option(None, "--limit", "-n", help="Máximo de documentos"),
) -> None:
    """Baixa os PDFs de uma fonte (idempotente; pula duplicatas)."""
    from tatool.runner import run_download

    if source not in list_sources():
        typer.echo(
            f"Fonte desconhecida: {source}. Disponíveis: {', '.join(list_sources())}", err=True
        )
        raise typer.Exit(2)
    ok, failed = run_download(source, get_settings(), limit, typer.echo)
    typer.echo(f"{ok} ok, {failed} falhas")
    if failed:
        raise typer.Exit(1)


@app.command()
def metadata(
    source: str = typer.Option(..., "--source", "-s", help="Fonte de documentos"),
) -> None:
    """Grava só os metadados (título, ano, autores, orientadores, curso), sem baixar PDFs."""
    from tatool.runner import run_metadata

    if source not in list_sources():
        typer.echo(
            f"Fonte desconhecida: {source}. Disponíveis: {', '.join(list_sources())}", err=True
        )
        raise typer.Exit(2)
    n, report = run_metadata(source, get_settings(), lambda n: typer.echo(f"{n} registros..." if isinstance(n, int) else n))
    typer.echo(f"{n} registros gravados")
    _echo_dedupe(report)


def _echo_dedupe(report: dict) -> None:
    typer.echo(
        f"{report['duplicates']} duplicatas (de {report['kept']} TCCs) ficam fora de buscas e "
        f"listagens; {len(report['indexed_duplicates'])} saíram do índice local"
    )


@app.command()
def dedupe() -> None:
    """Recalcula as duplicatas (mesmo TCC em duas fontes ou duas vezes no acervo)."""
    from tatool.runner import run_dedupe

    _echo_dedupe(run_dedupe(get_settings()))


@app.command("push-index")
def push_index(
    url: str = typer.Option(..., "--url", help="Qdrant servidor (ex.: túnel SSH para a VPS)"),
    full: bool = typer.Option(False, "--full", help="Reenvia tudo, não só o que mudou"),
) -> None:
    """Envia o índice local para um Qdrant servidor (incremental)."""
    from qdrant_client import QdrantClient

    from tatool.metadata.repo import DocumentRepo
    from tatool.store.push import push_index as push

    settings = get_settings()
    repo = DocumentRepo(settings.sqlite_path)
    local = QdrantClient(path=str(settings.qdrant_path))
    remote = QdrantClient(url=url, timeout=120)
    try:
        counts = push(local, remote, settings.qdrant_collection, repo.ingested_versions(),
                      progress=typer.echo, full=full)
    finally:
        local.close()
        repo.close()
    typer.echo(
        f"{counts['documents']} TCCs enviados ({counts['chunks']} trechos), "
        f"{counts['deleted']} apagados do servidor"
    )


@app.command()
def ingest(
    source: str | None = typer.Option(None, "--source", "-s", help="Fonte (padrão: todas)"),
    force: bool = typer.Option(False, "--force", help="Reprocessa mesmo se já ingerido"),
    limit: int | None = typer.Option(None, "--limit", "-n", help="Máximo de documentos novos"),
) -> None:
    """Extrai, vetoriza e indexa os PDFs (incremental)."""
    from tatool.runner import run_ingest

    def progress(doc_id: str, status: str) -> None:
        if status != "missing":  # PDFs ainda não baixados não poluem a saída
            typer.echo(f"[{status}] {doc_id}")

    counts = run_ingest(get_settings(), source, force, limit, progress)
    typer.echo(str(counts))
    if counts["failed"]:
        raise typer.Exit(1)


@app.command()
def search(
    query: str = typer.Argument(..., help="Consulta em linguagem natural"),
    limit: int = typer.Option(5, "--limit", "-n"),
    year: int | None = typer.Option(None, "--year"),
    source: str | None = typer.Option(None, "--source", "-s"),
) -> None:
    """Busca semântica no acervo."""
    from tatool.embeddings import get_embedder
    from tatool.metadata.repo import DocumentRepo
    from tatool.search.service import SearchService
    from tatool.store import get_store

    settings = get_settings()
    service = SearchService(get_embedder(settings), get_store(settings), DocumentRepo(settings.sqlite_path))
    for hit in service.search(query, limit=limit, year=year, source=source):
        typer.echo(f"{hit.score:.3f}  {hit.year}  {hit.title}")
        for sn in hit.snippets[:1]:
            typer.echo(f"        p.{sn.get('page')}: {sn['text'][:160]}...")


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(8000, "--port"),
) -> None:
    """Sobe a API e o frontend."""
    import uvicorn

    uvicorn.run("tatool.runner:create_default_app", factory=True, host=host, port=port)


if __name__ == "__main__":
    app()
