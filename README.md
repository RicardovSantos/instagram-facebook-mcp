<p align="center"><img src="docs/images/banner.svg" alt="instagram-facebook-mcp" width="100%"></p>

<p align="center">
  <a href="https://github.com/RicardovSantos/instagram-facebook-mcp/actions/workflows/ci.yml"><img src="https://github.com/RicardovSantos/instagram-facebook-mcp/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/python-3.12-3776ab" alt="Python 3.12">
  <img src="https://img.shields.io/badge/licen%C3%A7a-MIT-green" alt="MIT">
</p>

Servidor [MCP](https://modelcontextprotocol.io) que liga o Claude (ou qualquer cliente MCP) ao **Instagram** e às **Páginas do Facebook** pela API oficial da Meta (Graph API): analisar desempenho, publicar, agendar e moderar comentários. **Publicar, comentar, responder, ocultar e apagar passam por prévia + código + confirmação.**

<p align="center"><img src="docs/images/fluxo-confirmacao.svg" alt="Prévia, código e confirmação antes de qualquer publicação" width="90%"></p>

> **Atenção:** publicações são públicas e, pela API, não podem ser apagadas. Leia o [SECURITY.md](SECURITY.md) antes de usar com contas reais.

## Por que eu fiz este MCP

| Problema | Solução |
|---|---|
| Eu queria ver métricas, achar comentários sem resposta e publicar no Instagram da empresa pela conversa, e a única opção pronta era um servidor da comunidade. | API oficial da Meta, com publicação, resposta e agendamento sempre por prévia e código. |

## O que faz (29 ferramentas)

**Leitura livre:** perfil, posts, detalhe do post com insights, ranking dos melhores posts, stories no ar, comentários (e quais ainda não foram respondidos), marcações, insights da conta, série diária, audiência, pesquisa de hashtag, perfil público de outra conta profissional, cota de publicação, fila de agendados, histórico de ações. Também lê os comentários das Páginas do Facebook.

**Escrita em duas etapas** (prévia + código `EP-XXXXX`, uso único, 15 min):

| Ferramenta | Para quê |
|---|---|
| `preparar_publicacao` | Foto, carrossel (2 a 10 mídias), reels ou story; opcionalmente em Páginas do Facebook (`facebook=["MinhaPagina"]`, `instagram=False` para só Facebook) e com horário (`quando`) |
| `preparar_responder_comentario` / `preparar_comentar` | Responder ou fazer um comentário no Instagram |
| `preparar_ocultar_comentario` / `preparar_apagar_comentario` | Ocultar (reversível) ou apagar (irreversível) |
| `preparar_responder_comentario_facebook` / `preparar_ocultar_comentario_facebook` | Moderação nas Páginas |
| `confirmar_acao`, `cancelar_acao`, `cancelar_agendamento`, `acoes_pendentes` | Fila de confirmação e de agendados |

**Agendamento próprio:** com `quando`, o post vai para uma fila (SQLite em `/data`). O OK vale **uma vez**, na hora de agendar; o servidor publica sozinho no horário. Há teto diário (`LIMITE_POSTS_DIA`), tentativas automáticas em caso de falha e descarte de item que passou muito do horário (`ATRASO_MAX_MIN`).

**Fora do alcance da API:** apagar ou editar post já publicado (só pelo app) e responder DM.

## Proteções embutidas

- `preparar_*` nunca publica; só `confirmar_acao` executa. Código de uso único, expira em 15 min, cancelável.
- Apagar comentário exige `confirmo_irreversivel=true`.
- Teto diário de posts; imagens do Cloudinary que não são JPEG são convertidas (o Instagram só aceita JPEG).
- `appsecret_proof` opcional em toda chamada; tokens mascarados em saída, log e auditoria.

## Configuração na Meta (uma vez)

1. Conta do Instagram **Profissional**, vinculada a uma Página do Facebook.
2. App em [developers.facebook.com](https://developers.facebook.com) e um **usuário do sistema** em [business.facebook.com/settings](https://business.facebook.com/settings), com a Página e a conta do Instagram atribuídas (controle total).
3. Gere o token com as permissões listadas em `.env.example` e coloque em `IG_ACCESS_TOKEN` (painel de segredos do host, **nunca** no repositório). A chave secreta do app (*Configurações do app → Básico*) vai em `META_APP_SECRET`.

> Para só **analisar** (sem publicar), gere o token **sem** `instagram_content_publish` e sem as permissões `*_manage_*`/`pages_manage_posts`: a Meta deve recusar qualquer escrita (confirme com uma ação de teste). É a defesa mais forte, porque não depende de confirmação.

## Começando

```bash
git clone https://github.com/RicardovSantos/instagram-facebook-mcp
cd instagram-facebook-mcp
cp .env.example .env        # preencha (tabela abaixo)
docker compose up --build   # ou: pip install -r requirements.txt && python -m app.server
```

Endpoint: `http://127.0.0.1:8000/<MCP_SECRET>/mcp`. Para expor na internet, use proxy reverso com HTTPS. No Claude: *Configurações → Conectores → Adicionar conector personalizado*. Também aceita `Authorization: Bearer <MCP_SECRET>`. **A URL com o segredo é a senha do MCP**: se vazar, troque `MCP_SECRET` e reinicie. As mídias precisam ser URLs públicas `https` (imagem JPEG, vídeo MP4).

### Variáveis de ambiente

| Variável | Obrigatória | Onde obter / para quê |
|---|---|---|
| `MCP_SECRET` | **sim** | Mínimo 24 caracteres: `python -c "import secrets;print(secrets.token_urlsafe(32))"`. Sem ele o servidor não sobe |
| `IG_ACCESS_TOKEN` | **sim** | Token do usuário do sistema (passo 3). Sem ele o servidor não sobe |
| `META_APP_SECRET` | recomendada | Chave secreta do app; ativa o `appsecret_proof` |
| `IG_USERNAME` / `IG_USER_ID` | não | Qual conta usar quando o token enxerga mais de uma. Vazio: a primeira achada |
| `META_API_VERSION` | não | Padrão `v26.0` |
| `LIMITE_POSTS_DIA` / `ATRASO_MAX_MIN` | não | Teto de posts em 24 h (10) e atraso máximo para publicar um agendado (180 min) |
| `AUDITORIA_ARQUIVO` / `FILA_ARQUIVO` | não | Caminhos no volume `/data` |
| `PORT` | não | Padrão `8000` |

## Testes

```bash
pip install -r requirements.txt pytest
python -m pytest -q          # ou: python -m unittest discover -s tests
```

Os 34 testes rodam sem rede nem credencial (Graph API simulada). Cobrem prévia sem publicação, código de uso único e expiração, fila (agendar, atraso, nova tentativa, teto diário, recuperação de item travado), publicação no Facebook, comentários e autenticação por caminho. O CI roda testes e varredura de segredos (gitleaks).

## Segurança e limitações

Veja [SECURITY.md](SECURITY.md).

## Licença

[MIT](LICENSE) · Ricardo Santos
