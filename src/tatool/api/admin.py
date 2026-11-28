"""Jobs administrativos: Protocol do runner, stub padrão e registro de jobs em memória."""

import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Protocol


class AdminRunner(Protocol):
    """Hook injetável. Cada método pode retornar uma mensagem de resultado."""

    def download(self, source: str | None = None) -> str | None: ...

    def ingest(self) -> str | None: ...


class StubAdminRunner:
    def download(self, source: str | None = None) -> str | None:
        raise NotImplementedError("not implemented")

    def ingest(self) -> str | None:
        raise NotImplementedError("not implemented")


@dataclass
class Job:
    id: str
    kind: str
    params: dict = field(default_factory=dict)
    status: str = "queued"
    message: str | None = None
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None

    def as_dict(self) -> dict:
        return asdict(self)


class JobRegistry:
    def __init__(self, runner: AdminRunner):
        self.runner = runner
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def create(self, kind: str, **params) -> Job:
        job = Job(id=uuid.uuid4().hex[:12], kind=kind, params=params)
        with self._lock:
            self._jobs[job.id] = job
        return job

    def list(self) -> list[Job]:
        with self._lock:
            return sorted(self._jobs.values(), key=lambda j: j.started_at, reverse=True)

    def busy(self) -> bool:
        return any(j.status in ("queued", "running") for j in self.list())

    def run(self, job: Job) -> None:
        """Executado em BackgroundTasks."""
        job.status = "running"
        try:
            if job.kind == "download":
                job.message = self.runner.download(job.params.get("source"))
            else:
                job.message = self.runner.ingest()
            job.status = "done"
        except NotImplementedError as e:
            job.status, job.message = "not_implemented", str(e) or "not implemented"
        except Exception as e:  # noqa: BLE001 - registrar qualquer falha no job
            job.status, job.message = "error", f"{type(e).__name__}: {e}"
        finally:
            job.finished_at = time.time()
