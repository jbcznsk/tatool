# Deploy na VPS

Arquitetura: a VPS só **serve** as buscas. A ingestão roda no seu computador (Qdrant embutido em
`data/qdrant`) e o resultado é enviado com `sync-data-linux.sh` ou `sync-data-mac.sh`: o índice
vai, por túnel SSH, para o **Qdrant servidor** da VPS (só o que mudou); o banco `data/tatool.db` e
os PDFs vão por rsync.

```
Internet ──> Caddy (80/443, HTTPS automático, /srv/caddy) ──rede "web"──> tatool:8000 (/srv/tatool)
                                                                            │ rede interna
                                                                            └──> qdrant:6333 (dados em /srv/tatool/qdrant)
```

O Qdrant não tem porta aberta: só o app e o túnel SSH do script chegam nele. Os vetores ficam em
disco (mmap), então o acervo pode crescer sem caber inteiro na RAM.

**Busca híbrida.** Cada trecho tem dois vetores: o semântico (embedding, acha o assunto mesmo
com outras palavras) e um esparso de termos (estilo BM25, acha siglas, nomes e termos exatos). O
Qdrant junta os dois rankings por RRF. A VPS é sempre híbrida: o envio calcula o vetor de termos
do texto de cada trecho quando o índice local não o tem, então um índice local antigo não precisa
de migração. Na primeira vez, o script recria a coleção na VPS e manda tudo; o Qdrant de lá leva
um tempo montando o índice, e a busca pode dar timeout nesse intervalo (veja Problemas comuns).
Só para a busca híbrida no `tatool serve` local, migre o índice local com `tatool hybrid-index`
(rápido em índices pequenos como `data/`; em `data-teste`, com 720 mil trechos, o Qdrant embutido
leva horas: não vale a pena).

O Caddy é compartilhado: outros projetos na mesma VPS só precisam entrar na rede `web` e ganhar
um arquivo em `/srv/caddy/sites/<projeto>.caddy`.

## 1. Primeira vez

No **seu computador**, coloque sua chave SSH no root da VPS (pede a senha do root uma vez):
```bash
ssh-copy-id root@IP-DA-VPS        # sem chave? gere antes com: ssh-keygen -t ed25519
```

Na **VPS** (`ssh root@IP-DA-VPS`):
```bash
curl -fsSL https://raw.githubusercontent.com/jbcznsk/tatool/main/deploy/bootstrap-vps.sh | bash -s -- [dominio]
```
Instala Docker, cria swap de 2 GB, cria o usuário de deploy (uid 1000), clona o repo em
`/srv/tatool`, sobe o app e o Caddy. Sem domínio, o site fica em `http://IP-DA-VPS`.
O primeiro build leva alguns minutos (baixa torch e o modelo de embeddings).

No **seu computador**, na raiz do repo, envie os dados com o script do seu sistema
(o script do passo anterior mostra o usuário certo):
```bash
./deploy/sync-data-linux.sh deploy@IP-DA-VPS   # Linux
./deploy/sync-data-mac.sh deploy@IP-DA-VPS     # macOS (o rsync nativo não aceita --info=progress2)
```

SSH numa porta diferente da 22? Crie um atalho em `~/.ssh/config` e use o nome dele no lugar de `deploy@IP`:
```
Host tatool
    HostName IP-DA-VPS
    Port 22022
    User deploy
```
```bash
./deploy/sync-data-mac.sh tatool
```

## 2. Atualizar

- **Acervo** (novos TCCs): `tatool metadata -s FONTE` (marca as duplicatas) → `tatool download -s FONTE` →
  `tatool ingest` → `./deploy/sync-data-linux.sh deploy@IP` (ou `sync-data-mac.sh`).
- **Duplicatas** (o mesmo TCC em duas fontes, ou duas vezes no acervo): `tatool dedupe` recalcula. A
  duplicata fica no banco mas some das buscas e listagens; o link antigo redireciona para a que ficou.
- **Código**: `ssh deploy@IP /srv/tatool/deploy/update.sh`, ou automático (abaixo). Branch de teste: veja a seção 4.

## 3. Deploy automático (opcional)

Em GitHub › Settings › Secrets and variables › Actions:
- variáveis `VPS_HOST` (IP ou domínio), `VPS_USER` (usuário de deploy) e, se o SSH não estiver na 22, `VPS_PORT`;
- variável `VPS_FINGERPRINT` (recomendado): impressão da chave do servidor, para o GitHub recusar um servidor
  falso. Pegue com `ssh-keyscan -p PORTA IP | ssh-keygen -lf -` (linha ECDSA, valor `SHA256:...`);
- segredo `VPS_SSH_KEY`: uma chave privada **só para isso** (`ssh-keygen -t ed25519 -f tatool-deploy`).
  Na VPS, adicione a pública em `~/.ssh/authorized_keys` do usuário de deploy presa ao script de atualização,
  assim a chave não abre um shell mesmo se vazar:
  ```
  command="/srv/tatool/deploy/update.sh",restrict ssh-ed25519 AAAA... tatool-deploy
  ```

Com isso, cada push na `main` roda `deploy/update.sh` na VPS. Para rodar à mão: Actions › Deploy VPS › Run workflow.

## 4. Ambiente de teste (qualquer branch)

Um segundo TATool, separado da produção, para testar uma branch (ex.: acervo maior) sem mexer
no site principal:

| | Produção | Teste |
|---|---|---|
| Endereço | tatool.jbcznsk.com | teste.tatool.jbcznsk.com |
| Pasta na VPS | `/srv/tatool` | `/srv/tatool-teste` |
| Container | `tatool` | `tatool-teste` |
| Código | sempre a `main` | a branch que você escolher |
| Dados | `sync-data-*.sh tatool` | `sync-data-*.sh tatool teste` |

**Publicar uma branch no teste:** Actions › Deploy VPS › Run workflow, escolha a branch e o
ambiente `teste`. Pelo terminal:
```bash
gh workflow run deploy.yml --ref minha-branch -f ambiente=teste
```
A branch precisa estar no GitHub (`git push`). Produção só aceita a `main`.

**Configuração (uma vez):**
1. Na VPS, como root: `mkdir -p /srv/tatool-teste && chown deploy:deploy /srv/tatool-teste`.
2. DNS: registro `A` `teste.tatool` → IP da VPS.
3. `/srv/caddy/sites/tatool-teste.caddy`:
   ```
   teste.tatool.jbcznsk.com {
   	encode gzip
   	reverse_proxy tatool-teste:8000
   }
   ```
   e recarregue o Caddy (comando em "Domínio").
4. Rode o primeiro deploy de teste e envie dados: `./deploy/sync-data-mac.sh tatool teste`.

O container de teste também tem `mem_limit` de 1,5 GB; com os dois no ar sobra bastante RAM.

## Domínio

Aponte um registro `A` do domínio para o IP da VPS e edite `/srv/caddy/sites/tatool.caddy`
trocando `:80` pelo domínio. Depois:
```bash
cd /srv/caddy && docker compose exec caddy caddy reload --config /etc/caddy/Caddyfile
```
O Caddy emite o certificado HTTPS sozinho. Libere as portas 80 e 443 no firewall do painel da HostGator, se houver.

## Servidor MCP (assistentes)

O app serve um servidor MCP em `/mcp` (Streamable HTTP, só leitura, sem login). Com ele, quem usa
Gemini, Claude, ChatGPT ou um agente de terminal consulta o acervo com o próprio plano; o servidor
não chama nenhum LLM. Para as respostas trazerem o link de cada TCC, defina no `.env` da raiz:
```
TATOOL_PUBLIC_URL=https://seu-dominio
```
Teste com `npx @modelcontextprotocol/inspector` apontando para `https://seu-dominio/mcp`. Como
conectar em cada assistente e a skill opcional: [`skills/tatool/`](../skills/tatool/).

## Problemas comuns

- **Logs**: `docker logs -f tatool` / `docker logs -f caddy`.
- **"Storage folder ... already accessed"** (no seu computador): o `tatool serve` local está com
  `data/qdrant` aberto. Pare-o antes de rodar `ingest` ou o script de envio.
- **Qdrant da VPS**: `docker logs -f tatool-qdrant`. Para reenviar o índice inteiro, abra o túnel
  como o script faz e rode `tatool push-index --url http://127.0.0.1:16333 --full`.
- **Busca vazia**: os dados não foram enviados, ou foram gerados com outro modelo de embedding
  (`TATOOL_EMBED_MODEL` tem que ser o mesmo da ingestão).
- **Busca dando timeout logo depois de um envio grande**: o Qdrant da VPS ainda está montando o
  índice (com 720 mil trechos, cerca de 1 h). Acompanhe com
  `ssh tatool 'docker exec tatool python -c "import json,urllib.request as u; r=json.load(u.urlopen(\"http://qdrant:6333/collections/tatool_chunks\"))[\"result\"]; print(r[\"status\"], r[\"indexed_vectors_count\"])"'`
  (`green` = pronto). Troque `tatool` por `tatool-teste` no teste.
- **Versões**: a imagem `qdrant/qdrant` no `docker-compose.yml` acompanha o `qdrant-client` local;
  atualize as duas juntas.
