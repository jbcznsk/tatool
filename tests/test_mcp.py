import json

import pytest
from fastapi.testclient import TestClient

from tatool.api.app import create_app
from tatool.config import Settings
from tatool.search.service import SearchService
from tests.test_api import Repo
from tests.test_search import ROWS, FakeEmbedder, MemStore

H = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"}
DOCS = {
    "s1/a": {
        "doc_id": "s1/a", "source": "s1", "title": "Doc A", "year": 2020,
        "abstract": "redes " * 200, "keywords": ["x"], "authors": ["Ana Silva"],
        "advisors": ["Marco Zanata"], "course": "Informática",
    },
    "s1/b c": {
        "doc_id": "s1/b c", "source": "s1", "title": "Doc B", "year": 2018,
        "authors": ["Beto"], "advisors": ["Outra Pessoa"],
    },
}


@pytest.fixture
def client():
    rows = [{**r, "doc_id": "s1/a" if r["doc_id"] == "a" else r["doc_id"]} for r in ROWS]
    service = SearchService(FakeEmbedder(), MemStore(rows), Repo(DOCS))
    app = create_app(Settings(public_url="https://tatool.ex/"), service=service, repo=Repo(DOCS))
    with TestClient(app) as c:  # o `with` roda o lifespan, que liga o gerenciador do MCP
        yield c


def rpc(c, method, params=None):
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    r = c.post("/mcp", headers=H, json=body)
    assert r.status_code == 200, r.text
    return r.json()["result"]


def call(c, name, **args):
    res = rpc(c, "tools/call", {"name": name, "arguments": args})
    text = res["content"][0]["text"]
    return res["isError"], (text if res["isError"] else json.loads(text))


def test_initialize_and_tools_are_read_only(client):
    init = rpc(client, "initialize", {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "teste", "version": "1"},
    })
    assert "buscar_pessoas" in init["instructions"]
    tools = {t["name"]: t for t in rpc(client, "tools/list")["tools"]}
    assert set(tools) == {
        "buscar_pessoas", "listar_tccs", "buscar_por_assunto", "ver_tcc", "sobre_acervo"
    }
    assert all(t["annotations"]["readOnlyHint"] for t in tools.values())


def test_people_then_list_by_advisor(client):
    err, out = call(client, "buscar_pessoas", nome="zanata")
    assert not err and out["pessoas"] == [{"nome": "Marco Zanata", "tccs": 1}]
    err, out = call(client, "listar_tccs", orientador="Marco Zanata")
    assert not err and not out["mais_resultados"]
    (doc,) = out["tccs"]
    assert doc["titulo"] == "Doc A" and doc["url"] == "https://tatool.ex/documento/s1/a"
    assert len(doc["resumo"]) <= 500 and doc["resumo"].endswith("…")


def test_list_paginates_and_needs_a_filter(client):
    err, out = call(client, "listar_tccs", ano=2018, limite=1)
    assert out["tccs"][0]["doc_id"] == "s1/b c" and not out["mais_resultados"]
    err, msg = call(client, "listar_tccs")
    assert err and "filtro" in msg


def test_search_and_details(client):
    err, out = call(client, "buscar_por_assunto", consulta="redes")
    assert not err and out["tccs"][0]["doc_id"] == "s1/a"
    err, out = call(client, "ver_tcc", doc_id="s1/b c")
    assert not err and out["url"] == "https://tatool.ex/documento/s1/b%20c"
    err, msg = call(client, "ver_tcc", doc_id="nada")
    assert err and "não encontrado" in msg
