import typer

from tatool.config import get_settings
from tatool.sources.registry import list_sources

app = typer.Typer(help="TATool - TCC Aggregation Tool", no_args_is_help=True)


@app.callback()
def main() -> None:
    """TATool."""


class _Bar:
    """Barra de progresso (rich). Fora de um terminal (em segundo plano, redirecionado para
    arquivo), escreve uma linha de texto a cada `every` itens."""

    def __init__(self, every: int = 50):
        from rich.progress import (
            BarColumn,
            MofNCompleteColumn,
            Progress,
            TextColumn,
            TimeElapsedColumn,
            TimeRemainingColumn,
        )

        self.every = every
        self.progress = Progress(
            TextColumn("[bold]{task.description}"), BarColumn(), MofNCompleteColumn(),
            TextColumn("{task.percentage:>5.1f}%"), TextColumn("· {task.fields[info]}"),
            TimeElapsedColumn(), TextColumn("restam"), TimeRemainingColumn(),
        )
        self.task = None

    def __enter__(self):
        self.progress.__enter__()
        return self

    def __exit__(self, *exc):
        return self.progress.__exit__(*exc)

    def start(self, description: str, total: int, info: str = "") -> None:
        self.task = self.progress.add_task(description, total=total, info=info)

    def step(self, info: str) -> None:
        self.progress.update(self.task, advance=1, info=info)
        t = self.progress.tasks[self.task]
        if not self.progress.console.is_terminal and (t.completed % self.every == 0 or t.finished):
            left = f"{t.time_remaining / 60:.0f} min" if t.time_remaining else "?"
            typer.echo(f"{t.completed}/{t.total} ({t.percentage:.1f}%) · {info} · restam {left}")


def _check_source(source: str | None) -> None:
    if source is not None and source not in list_sources():
        typer.echo(
            f"Fonte desconhecida: {source}. Disponíveis: {', '.join(list_sources())}", err=True
        )
        raise typer.Exit(2)


@app.command()
def download(
    source: str = typer.Option("ufpr_bcc", "--source", "-s", help="Fonte de documentos"),
    limit: int | None = typer.Option(None, "--limit", "-n", help="Máximo de documentos"),
    workers: int = typer.Option(3, "--workers", "-w", min=1, max=8,
                                help="Downloads em paralelo (seja gentil com a fonte)"),
) -> None:
    """Baixa os PDFs de uma fonte, com barra de progresso (retoma de onde parou; pula
    duplicatas). Erros ficam em <data_dir>/download-erros.log."""
    from tatool.runner import run_download

    _check_source(source)
    settings = get_settings()
    log_path = settings.data_dir / "download-erros.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    state = {"bytes": 0, "failed": 0}
    bar = _Bar()

    def on_start(total: int, have: int) -> None:
        typer.echo(f"{have} PDFs já baixados; faltam {total}.")
        bar.start(source, total, "0 MB · 0 falhas")

    def on_result(ref, path, err) -> None:
        if err is None:
            state["bytes"] += path.stat().st_size
        else:
            state["failed"] += 1
            with log_path.open("a", encoding="utf-8") as f:
                f.write(f"{ref.id}\t{ref.original_pdf_url or ref.url}\t{err}\n")
        bar.step(f"{state['bytes'] / 1e6:,.0f} MB · {state['failed']} falhas".replace(",", "."))

    typer.echo("Montando a lista do que falta baixar...")
    with bar:
        ok, failed = run_download(
            source, settings, limit, workers=workers, on_start=on_start, on_result=on_result
        )
    typer.echo(f"{ok} baixados, {failed} falhas" + (f" (veja {log_path})" if failed else ""))
    if failed:
        raise typer.Exit(1)


@app.command()
def metadata(
    source: str = typer.Option(..., "--source", "-s", help="Fonte de documentos"),
) -> None:
    """Grava só os metadados (título, ano, autores, orientadores, curso), sem baixar PDFs."""
    from tatool.runner import run_metadata

    _check_source(source)
    n, report = run_metadata(
        source, get_settings(),
        lambda n: typer.echo(f"{n} registros..." if isinstance(n, int) else n),
    )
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


@app.command("hybrid-index")
def hybrid_index() -> None:
    """Migra o índice local para a busca híbrida: acrescenta a cada trecho o vetor de termos
    (calculado do texto já indexado; não relê PDFs nem recalcula embeddings). Só serve para a
    busca local: o envio à VPS já calcula esse vetor. Lento em índices grandes. O índice antigo
    fica como backup em <qdrant_path>.antigo."""
    import shutil

    from qdrant_client import QdrantClient

    from tatool.store.migrate import make_hybrid
    from tatool.store.qdrant import has_sparse

    settings = get_settings()
    path, collection = settings.qdrant_path, settings.qdrant_collection
    if path is None or not path.exists():
        typer.echo(f"Índice local não encontrado ({path}).", err=True)
        raise typer.Exit(1)
    old_dir, new_dir = path.with_name(path.name + ".antigo"), path.with_name(path.name + ".nova")
    if old_dir.exists():
        typer.echo(f"Já existe {old_dir} (de uma migração anterior): apague-o antes.", err=True)
        raise typer.Exit(1)
    src = QdrantClient(path=str(path))
    if not src.collection_exists(collection) or has_sparse(src, collection):
        typer.echo("Nada a fazer: a coleção não existe ou já tem a busca híbrida.")
        src.close()
        return
    shutil.rmtree(new_dir, ignore_errors=True)
    dst = QdrantClient(path=str(new_dir))
    total = src.count(collection, exact=True).count - 1  # menos o ponto de metadados
    bar = _Bar(every=50)
    try:
        with bar:
            bar.start("vetores de termos", total, "")
            done = make_hybrid(src, dst, collection,
                               on_batch=lambda n: bar.progress.update(bar.task, advance=n))
    finally:
        src.close()
        dst.close()
    path.rename(old_dir)
    new_dir.rename(path)
    typer.echo(f"{done} trechos migrados. Backup do índice antigo: {old_dir} (apague quando "
               "conferir). Para o servidor, rode o sync: ele recria a coleção lá.")


@app.command()
def ingest(
    source: str | None = typer.Option(None, "--source", "-s", help="Fonte (padrão: todas)"),
    force: bool = typer.Option(False, "--force", help="Reprocessa mesmo se já ingerido"),
    limit: int | None = typer.Option(None, "--limit", "-n", help="Máximo de documentos novos"),
) -> None:
    """Extrai, vetoriza e indexa os PDFs (incremental), com barra de progresso. Erros ficam
    em <data_dir>/ingest-erros.log."""
    from tatool.runner import run_ingest

    _check_source(source)
    settings = get_settings()
    log_path = settings.data_dir / "ingest-erros.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    state = {"ok": 0, "skipped": 0, "failed": 0}
    bar = _Bar(every=25)

    def on_start(total: int) -> None:
        typer.echo(f"{total} PDFs baixados para verificar (os já indexados são pulados).")
        bar.start(source or "todas as fontes", total, "0 novos · 0 já indexados · 0 falhas")

    def progress(doc_id: str, status: str) -> None:
        if status == "missing":  # PDF ainda não baixado: não conta
            return
        state[status] += 1
        if status == "failed":
            with log_path.open("a", encoding="utf-8") as f:
                f.write(f"{doc_id}\n")
        bar.step(f"{state['ok']} novos · {state['skipped']} já indexados · "
                 f"{state['failed']} falhas")

    typer.echo("Carregando o modelo e montando a lista...")
    with bar:
        counts = run_ingest(settings, source, force, limit, progress, on_start=on_start)
    typer.echo(
        f"{counts['ingested']} indexados, {counts['skipped']} já estavam, "
        f"{counts['failed']} falhas, {counts['missing']} sem PDF baixado"
        + (f" (veja {log_path})" if counts["failed"] else "")
    )
    if counts["failed"]:
        raise typer.Exit(1)


@app.command()
def search(
    query: str = typer.Argument(..., help="Consulta em linguagem natural"),
    limit: int = typer.Option(5, "--limit", "-n"),
    year: int | None = typer.Option(None, "--year"),
    source: str | None = typer.Option(None, "--source", "-s"),
    mode: str = typer.Option("hibrida", "--mode", "-m", help="hibrida, semantica ou palavras"),
) -> None:
    """Busca no acervo (híbrida por padrão)."""
    from tatool.embeddings import get_embedder
    from tatool.metadata.repo import DocumentRepo
    from tatool.search.service import SearchService
    from tatool.store import get_store

    settings = get_settings()
    service = SearchService(get_embedder(settings), get_store(settings), DocumentRepo(settings.sqlite_path))
    for hit in service.search(query, limit=limit, year=year, source=source, mode=mode):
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
