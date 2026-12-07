# Deploy na VPS

Arquitetura: a VPS só **serve** as buscas. A ingestão roda no seu computador e o resultado
(`data/` + `resources/tccs/`) é enviado com `sync-data-linux.sh` ou `sync-data-mac.sh`.

```
Internet ──> Caddy (80/443, HTTPS automático, /srv/caddy) ──rede "web"──> tatool:8000 (/srv/tatool)
```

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

- **Acervo** (novos TCCs): `tatool download ...` → `tatool ingest` → `./deploy/sync-data-linux.sh deploy@IP` (ou `sync-data-mac.sh`).
- **Código**: `ssh deploy@IP /srv/tatool/deploy/update.sh`, ou automático (abaixo).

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

## Domínio

Aponte um registro `A` do domínio para o IP da VPS e edite `/srv/caddy/sites/tatool.caddy`
trocando `:80` pelo domínio. Depois:
```bash
cd /srv/caddy && docker compose exec caddy caddy reload --config /etc/caddy/Caddyfile
```
O Caddy emite o certificado HTTPS sozinho. Libere as portas 80 e 443 no firewall do painel da HostGator, se houver.

## Problemas comuns

- **Logs**: `docker logs -f tatool` / `docker logs -f caddy`.
- **"Storage folder ... already accessed"**: dois processos abriram `data/qdrant`. O app usa 1 worker;
  não rode `tatool` dentro da VPS com o container ligado.
- **Busca vazia**: os dados não foram enviados, ou foram gerados com outro modelo de embedding
  (`TATOOL_EMBED_MODEL` tem que ser o mesmo da ingestão).
- **Erro ao abrir o índice depois de atualizar dependências**: o formato do Qdrant embutido pode mudar
  entre versões do `qdrant-client`. Mantenha a versão local e a da imagem próximas, ou reingira.
