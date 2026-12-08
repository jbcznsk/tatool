import typer

from tatool.config import get_settings
from tatool.sources.registry import get_source, list_sources

app = typer.Typer(help="TATool - TCC Aggregation Tool", no_args_is_help=True)


@app.callback()
def main() -> None:
    """TATool."""


@app.command()
def download(
    source: str = typer.Option("ufpr_bcc", "--source", "-s", help="Fonte de documentos"),
    limit: int | None = typer.Option(None, "--limit", "-n", help="Máximo de documentos"),
) -> None:
    """Baixa os PDFs de uma fonte (idempotente)."""
    if source not in list_sources():
        typer.echo(
            f"Fonte desconhecida: {source}. Disponíveis: {', '.join(list_sources())}", err=True
        )
        raise typer.Exit(2)
    settings = get_settings()
    src = get_source(source)
    ok = failed = 0
    for i, ref in enumerate(src.list_documents()):
        if limit is not None and i >= limit:
            break
        try:
            path = src.download(ref, settings.pdf_dir)
            ok += 1
            typer.echo(f"[ok] {path}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            typer.echo(f"[erro] {ref.id}: {e}", err=True)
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
    n = run_metadata(source, get_settings(), lambda n: typer.echo(f"{n} registros..."))
    typer.echo(f"{n} registros gravados")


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
