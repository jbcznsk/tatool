from collections.abc import Callable

from tatool.sources.base import Source
from tatool.sources.ufpr_bcc import UfprBccSource
from tatool.sources.ufpr_datascience import UfprDataScienceSource

_SOURCES: dict[str, Callable[[], Source]] = {
    UfprBccSource.name: UfprBccSource,
    UfprDataScienceSource.name: UfprDataScienceSource,
}


def list_sources() -> list[str]:
    return sorted(_SOURCES)


def get_source(name: str) -> Source:
    try:
        return _SOURCES[name]()
    except KeyError:
        raise KeyError(f"fonte desconhecida: {name!r} (disponíveis: {', '.join(list_sources())})")
