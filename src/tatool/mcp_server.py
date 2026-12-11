"""Servidor MCP do TATool: deixa assistentes (Gemini, Claude, ChatGPT, CLIs) consultarem o acervo.

Fica em /mcp, no mesmo app FastAPI (transporte Streamable HTTP, sem sessão). É só leitura e não
pede login: quem raciocina é o modelo do assistente da pessoa; aqui só respondemos às consultas.

As ferramentas usam o que já existe: repo.find / list_people (filtros exatos) e SearchService
(busca por assunto). Ferramentas síncronas rodam numa thread do SDK, então a busca semântica não
trava o servidor."""

from typing import Any, Literal
from urllib.parse import quote

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations

from tatool.search.service import field

MCP_PATH = "/mcp"
MAX_LIST = 200  # teto de TCCs por chamada de listar_tccs
MAX_SEARCH = 20
ABSTRACT_CHARS = 500  # resumo recortado nas listagens (ver_tcc devolve inteiro)

INSTRUCTIONS = """TATool é um acervo de Trabalhos de Conclusão de Curso (TCCs), a maioria da UFPR.
Use estas ferramentas para responder perguntas sobre o acervo:
- Perguntas sobre uma pessoa (orientador, coorientador, autor): resolva o nome com buscar_pessoas
  antes de filtrar. Se mais de uma pessoa servir, diga quais são e pergunte qual é.
- "Todos os TCCs de X", "o que X orientou em 2019": listar_tccs (filtros exatos).
- Perguntas sobre um tema ("TCCs sobre grafos"): buscar_por_assunto, com orientador ou ano se a
  pergunta disser.
- Detalhes de um TCC (resumo completo, pessoas): ver_tcc.
Responda só com o que as ferramentas devolverem; não invente títulos, nomes nem anos. Cite cada TCC
pelo título, com o ano e o link ("url") quando houver."""

READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False, idempotent_hint=True)
Papel = Literal["advisor", "coadvisor", "author"]


def _clip(text: Any, limit: int) -> str | None:
    if not text:
        return None
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + "…"


def build_mcp(deps, public_url: str | None = None) -> MCPServer:
    """Cria o servidor MCP sobre o contêiner de dependências do app (repo e serviço de busca)."""
    base = (public_url or "").rstrip("/")

    def url(doc_id: str) -> str | None:
        return f"{base}/documento/{quote(doc_id, safe='/')}" if base else None

    def summary(doc: Any, abstract: Any = None) -> dict:
        doc_id = field(doc, "doc_id")
        out = {
            "doc_id": doc_id,
            "titulo": field(doc, "title") or doc_id,
            "ano": field(doc, "year"),
            "curso": field(doc, "course"),
            "autores": list(field(doc, "authors") or []),
            "orientadores": list(field(doc, "advisors") or []),
            "coorientadores": list(field(doc, "coadvisors") or []),
            "palavras_chave": list(field(doc, "keywords") or []),
            "resumo": _clip(abstract if abstract is not None else field(doc, "abstract"),
                            ABSTRACT_CHARS),
            "url": url(doc_id),
        }
        return {k: v for k, v in out.items() if v not in (None, [], "")}

    server = MCPServer(
        name="tatool",
        title="TATool: acervo de TCCs",
        instructions=INSTRUCTIONS,
        website_url=base or None,
    )

    @server.tool(annotations=READ_ONLY)
    def buscar_pessoas(nome: str, papel: Papel = "advisor", limite: int = 10) -> dict:
        """Encontra pessoas do acervo pelo nome e diz quantos TCCs cada uma tem.

        O nome pode ser parcial e sem acento ("vieira", "jose silva"): cada palavra precisa
        aparecer no nome, em qualquer ordem. Use antes de listar_tccs para achar o nome exato.

        Args:
            nome: parte do nome da pessoa.
            papel: advisor (orientou), coadvisor (coorientou) ou author (escreveu).
            limite: máximo de pessoas devolvidas (1 a 50).
        """
        people = deps.repo.list_people(papel, q=nome, limit=max(1, min(limite, 50)))
        return {"pessoas": [{"nome": p["name"], "tccs": p["documents"]} for p in people]}

    @server.tool(annotations=READ_ONLY)
    def listar_tccs(
        orientador: str | None = None,
        autor: str | None = None,
        ano: int | None = None,
        curso: str | None = None,
        limite: int = 100,
        pular: int = 0,
    ) -> dict:
        """Lista TCCs por filtros exatos, do mais recente ao mais antigo.

        Use para perguntas como "quais TCCs o professor X orientou" ou "TCCs de 2018 do curso Y".
        Orientador inclui coorientação. Nomes casam palavra a palavra, sem acento. Cada TCC vem
        com título, ano, pessoas, palavras-chave e o começo do resumo. Passe pelo menos um filtro.

        Args:
            orientador: nome do orientador (de preferência como buscar_pessoas devolveu).
            autor: nome de quem escreveu o TCC.
            ano: ano de defesa.
            curso: nome do curso, como aparece nos TCCs (ex.: "Ciência da Computação").
            limite: máximo de TCCs (1 a 200).
            pular: quantos pular, para paginar quando "mais_resultados" vier verdadeiro.
        """
        if not any((orientador, autor, ano, curso)):
            raise ToolError("passe pelo menos um filtro (orientador, autor, ano ou curso)")
        limite = max(1, min(limite, MAX_LIST))
        docs = deps.repo.find(
            advisor=orientador, author=autor, year=ano, course=curso,
            limit=limite + 1, offset=max(0, pular),
        )
        return {
            "tccs": [summary(d) for d in docs[:limite]],
            "mais_resultados": len(docs) > limite,
        }

    @server.tool(annotations=READ_ONLY)
    def buscar_por_assunto(
        consulta: str,
        orientador: str | None = None,
        ano: int | None = None,
        limite: int = 10,
        autor: str | None = None,
    ) -> dict:
        """Busca TCCs por assunto, no texto inteiro dos trabalhos.

        Junta busca por significado (acha o tema mesmo com outras palavras) e por termos (acha
        siglas e nomes exatos). Devolve os TCCs mais relevantes primeiro, com trechos do texto.

        Args:
            consulta: o assunto, em poucas palavras (ex.: "detecção de fraude com grafos").
            orientador: opcional; restringe aos TCCs orientados ou coorientados por essa pessoa.
            ano: opcional; só TCCs desse ano.
            limite: máximo de TCCs (1 a 20).
            autor: opcional; restringe aos TCCs escritos por essa pessoa.
        """
        hits = deps.service.search(
            consulta, limit=max(1, min(limite, MAX_SEARCH)), year=ano, advisor=orientador,
            author=autor,
        )
        out = []
        for h in hits:
            doc = {"doc_id": h.doc_id, "title": h.title, "year": h.year, "course": h.course,
                   "authors": h.authors, "advisors": h.advisors}
            item = summary(doc, h.abstract)
            trechos = [_clip(s["text"], 400) for s in h.snippets]
            if trechos:
                item["trechos"] = [{"texto": t, "pagina": s.get("page")}
                                   for t, s in zip(trechos, h.snippets)]
            out.append(item)
        return {"tccs": out}

    @server.tool(annotations=READ_ONLY)
    def ver_tcc(doc_id: str) -> dict:
        """Dados completos de um TCC: resumo inteiro, pessoas, curso, palavras-chave e links.

        Args:
            doc_id: identificador devolvido pelas outras ferramentas.
        """
        doc = deps.repo.get(doc_id)
        if doc is not None and field(doc, "duplicate_of"):  # duplicata: responde pelo que ficou
            doc = deps.repo.get(field(doc, "duplicate_of"))
        if doc is None:
            raise ToolError(f"TCC não encontrado: {doc_id}")
        item = summary(doc)
        item["resumo"] = field(doc, "abstract")
        item["pagina_original"] = field(doc, "original_url")
        return {k: v for k, v in item.items() if v not in (None, [], "")}

    @server.tool(annotations=READ_ONLY)
    def sobre_acervo() -> dict:
        """Quantos TCCs o acervo tem, de quais fontes e de quais anos."""
        stats = deps.repo.stats()
        info = deps.repo.list_sources_and_years()
        return {"estatisticas": stats, "fontes_e_anos": info}

    return server


def mcp_routes(server: MCPServer) -> list:
    """Rotas Starlette do transporte, para entrar no roteador do FastAPI. Sem sessão (cada POST é
    independente) e com resposta em JSON: mais simples atrás do Caddy e sem estado a perder.

    A proteção contra DNS rebinding do SDK serve para servidores locais; este é público e só
    leitura, então fica desligada (senão só aceitaria Host localhost)."""
    app = server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    return list(app.routes)
