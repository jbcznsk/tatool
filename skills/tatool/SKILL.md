---
name: tatool
description: Consulta o acervo de TCCs do TATool (UFPR) - quem orientou o quê, temas dos trabalhos de um professor, TCCs sobre um assunto, de um ano ou curso. Use quando a pessoa perguntar sobre TCCs, orientadores, coorientadores ou autores de trabalhos de conclusão de curso da UFPR.
---

# TATool: acervo de TCCs

O TATool tem um servidor MCP com as ferramentas `buscar_pessoas`, `listar_tccs`,
`buscar_por_assunto`, `ver_tcc` e `sobre_acervo`. Se elas não estiverem disponíveis, diga à pessoa
para conectar o servidor (ver "Conectar" abaixo) em vez de responder de memória.

## Como responder

1. **Pergunta sobre uma pessoa** ("TCCs orientados pelo professor Fulano"): chame
   `buscar_pessoas` com o nome (papel `advisor`, `coadvisor` ou `author`). Se vier mais de uma
   pessoa possível, mostre as opções e pergunte qual é. Depois use o nome exato em `listar_tccs`.
2. **Todos os trabalhos de alguém, de um ano ou curso**: `listar_tccs`. Se `mais_resultados` vier
   verdadeiro, pagine com `pular`.
3. **Tema** ("TCCs sobre visão computacional", "algum TCC do Fulano sobre grafos?"):
   `buscar_por_assunto`, passando `orientador` ou `ano` quando a pergunta disser.
4. **Detalhes de um trabalho**: `ver_tcc` com o `doc_id`.

Para "quais foram os temas", agrupe os TCCs por assunto a partir dos títulos, palavras-chave e
resumos, e diga quantos há em cada grupo.

## Regras

- Use só o que as ferramentas devolverem. Não invente títulos, nomes, anos nem links.
- Cite cada TCC pelo título e ano, com o link (`url`) quando vier.
- Se nada for encontrado, diga isso e sugira outra grafia do nome ou outro termo.
- Responda na língua da pergunta.

## Conectar

URL do servidor: `https://<endereço do TATool>/mcp` (Streamable HTTP, sem autenticação).

- **Gemini (app):** adicione um app personalizado informando a URL do servidor MCP.
- **Claude (claude.ai):** Configurações → Conectores → adicionar conector personalizado com a URL.
- **Claude Code:** `claude mcp add --transport http tatool https://<endereço>/mcp`
- **Gemini CLI:** em `~/.gemini/settings.json`:
  `{"mcpServers": {"tatool": {"httpUrl": "https://<endereço>/mcp"}}}`
- **ChatGPT:** Configurações → Conectores (modo desenvolvedor) → criar, com a URL.

Para instalar esta skill, copie a pasta `tatool/` para `~/.claude/skills/` (Claude Code) ou
`~/.gemini/skills/` (Gemini CLI).
