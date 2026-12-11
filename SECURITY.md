# Segurança

## Modelo de ameaça (resumo)

Este servidor publica em nome de uma conta do Instagram e de Páginas do Facebook, e modera comentários. Publicações são **públicas e sem volta pela API**. Leitura é livre; **toda escrita passa por prévia, código e confirmação**.

| Risco | Defesa |
|---|---|
| Acesso sem credencial | `MCP_SECRET` com no mínimo 24 caracteres e `IG_ACCESS_TOKEN` obrigatório: sem eles o servidor **recusa subir**. Comparação em tempo constante (`hmac.compare_digest`). Qualquer caminho sem o segredo responde 404; `/health` devolve só status |
| Publicação sem querer | `preparar_*` nunca publica; só `confirmar_acao` executa. Código de **uso único**, expira em 15 min, cancelável. Coberto por testes |
| Apagar comentário por engano | Exige `confirmo_irreversivel=true` além do código |
| Spam por loop ou erro | Teto diário (`LIMITE_POSTS_DIA`) vale para publicação imediata e para a fila; a cota da própria Meta também se aplica |
| Agendado velho publicado fora de hora | Item que passou de `ATRASO_MAX_MIN` é descartado, não publicado |
| Vazamento de credenciais | Só em variável de ambiente, fora da URL; mascaradas em saídas, erros, logs e auditoria |
| Texto de terceiros virar instrução | Comentários, legendas, nomes de perfil e respostas da Meta são tratados como dados |
| Container com privilégio demais | Roda como usuário sem privilégios (uid 10001) |

## O que **não** está coberto

- **Agendamento e a confirmação:** com `quando`, o OK vale uma vez, na hora de agendar. O servidor publica sozinho depois, sem nova confirmação. Cancele com `cancelar_agendamento`; a fila fica em `FILA_ARQUIVO`, então quem altera esse arquivo altera o que será publicado. Proteja o volume `/data`.
- **A confirmação é uma convenção, não uma barreira técnica.** O servidor não sabe se uma pessoa aprovou a prévia: quem chama `confirmar_acao` com o código correto executa. A proteção depende de o cliente (o Claude) só confirmar após o OK explícito do usuário e de o `MCP_SECRET` estar protegido. Um agente induzido por texto malicioso (por exemplo, um comentário) poderia tentar confirmar sozinho. O teto diário limita o estrago, mas não o elimina. A defesa mais forte é gerar o token **sem** as permissões de escrita quando só análise basta.
- Se a conta tem mais de uma conta de Instagram atribuída ao token e `IG_USERNAME`/`IG_USER_ID` estão vazios, o servidor usa a **primeira** encontrada. Defina a conta explicitamente.
- Conforme o padrão da Graph API, o token segue como parâmetro de consulta nas chamadas HTTPS à Meta; o servidor não o registra em log, mas um proxy de saída que registre URLs o veria.
- O token do usuário do sistema não expira. Dê só os ativos necessários e revogue em *Usuários do sistema → Revogar tokens* se houver suspeita.
- O segredo vai na URL (`/<MCP_SECRET>/mcp`) por compatibilidade com clientes sem cabeçalho. Logs de proxy podem registrar a URL: trate-a como senha. `Authorization: Bearer` também é aceito.
- A proteção contra DNS rebinding do SDK está desligada (atrás de proxy com domínio próprio); o segredo é a defesa.
- Não há TLS embutido nem limite de requisições de entrada: use proxy reverso. O segredo é único, sem rotação automática (troque `MCP_SECRET` e reinicie).

## Desligar em emergência

Pare o serviço (a fila para de publicar), apague o arquivo da fila se quiser descartar agendados e revogue o token.

## Reportar uma vulnerabilidade

Abra uma *security advisory* privada em **Security → Report a vulnerability** neste repositório. Não abra issue pública com detalhes de exploração.
