# VCCChat - Sincronização incremental persistente

> **Contrato atualizado - SEC-001**
>
> Os cursores atuais utilizam a versao V3 e a identidade
> persistente sync_state.generation_id.
> A revisao Alembic atual e d71b9e204acf.
> Os cursores V1 e V2 sao rejeitados.
> As descricoes anteriores do formato V2 e derivacao
> sem geracao foram substituidas pelo novo contrato.
> A rotacao da geracao apos restauro e obrigatoria.
>
> Consultar [SEC-001](SEC-001-v0.0.5.md).

## 1. Identificação

- Versão de desenvolvimento: v0.0.5
- Fase: 6.2
- API: REST / JSON
- Base de dados: SQLite
- ORM: SQLAlchemy Async
- Migração Alembic: c62a4f901bde
- Formato dos cursores: V2
- Estado: Implementado e validado

## 2. Objetivo

Permitir que os clientes recuperem alterações ocorridas
durante períodos de desconexão, sem necessitarem de
descarregar novamente todos os dados.

A sincronização incremental complementa as notificações
WebSocket e a sincronização REST paginada.

## 3. Arquitetura

    Cliente
       |
       +-- REST API
       |
       +-- WebSocket
       |
    VCCChat Server
       |
       +-- Serviços de conversas e mensagens
       |
       +-- Serviço de sincronização incremental
       |
    SQLite
       |
       +-- conversations
       +-- conversation_members
       +-- messages
       +-- message_status
       +-- sync_changes
       +-- sync_state

Os dados funcionais e os respetivos eventos incrementais
são persistidos na mesma transação.

As notificações WebSocket são publicadas após a
confirmação da operação na base de dados.

## 4. Modelo de dados

### 4.1. sync_changes

| Campo | Descrição |
|---|---|
| sequence_id | Sequência global persistente |
| event_type | Tipo de evento |
| conversation_id | Identificador da conversa |
| message_id | Identificador opcional da mensagem |
| user_id | Destinatário do evento incremental |
| subject_user_id | Utilizador associado ao evento |
| created_at | Data de criação em UTC |

A sequência utiliza SQLite INTEGER PRIMARY KEY AUTOINCREMENT.

Índices:

- ix_sync_changes_user_sequence
- ix_sync_changes_created_at

### 4.2. sync_state

| Campo | Descrição |
|---|---|
| id | Identificador único do estado: 1 |
| last_sequence_id | Última sequência global persistida |
| min_valid_sequence_id | Limite mínimo de sincronização |

A sequência global é preservada após reinícios e
não é reiniciada quando os eventos antigos são removidos.

## 5. Eventos suportados

| Evento | Descrição |
|---|---|
| conversation.created | Conversa criada |
| conversation.member_added | Participante adicionado |
| conversation.member_removed | Participante removido |
| message.created | Mensagem criada |
| message.delivered | Entrega confirmada |
| message.read | Leitura confirmada |
| message.deleted | Mensagem eliminada |

Os eventos são associados aos destinatários autorizados.

As confirmações de entrega e leitura não são
distribuídas indiscriminadamente a todos os membros.

Uma confirmação de leitura pode originar também
um evento de entrega implícita.

## 6. API REST

Todos os endpoints de sincronização requerem
autenticação JWT válida.

### 6.1. Obter checkpoint

    GET /api/v1/sync/checkpoint

Resposta HTTP 200:

    {
        "cursor": "<opaque-cursor>"
    }

O cursor representa a posição atual da sincronização
para o utilizador autenticado.

### 6.2. Obter alterações incrementais

    GET /api/v1/sync/changes?cursor=<cursor>&limit=50

Parâmetros:

| Parâmetro | Obrigatório | Descrição |
|---|---|---|
| cursor | Sim | Cursor anteriormente emitido |
| limit | Não | Número máximo de eventos, entre 1 e 100 |

O limite predefinido é 50.

Estrutura da resposta:

    {
        "items": [],
        "next_cursor": "<opaque-cursor>",
        "has_more": false
    }

Cada evento contém:

- event_type
- conversation_id
- message_id
- subject_user_id
- created_at

Os identificadores opcionais podem ser nulos.

Os eventos são devolvidos por ordem crescente
da sequência interna.

O cliente não necessita de conhecer essa sequência.

### 6.3. Sincronização REST paginada

Endpoints complementares:

    GET /api/v1/sync/conversations

    GET /api/v1/sync/conversations/{conversation_id}/messages

Estes endpoints permitem obter o estado atual
das conversas, mensagens e respetivos estados.

Os cursores destes endpoints são independentes
dos cursores de sincronização incremental.

### 6.4. Respostas HTTP

| Código | Significado |
|---|---|
| 200 | Pedido processado |
| 400 | Cursor incremental inválido |
| 401 | Autenticação inválida ou expirada |
| 410 | Cursor expirado devido à retenção |
| 422 | Parâmetros inválidos ou em falta |
| 500 | Erro interno do servidor |

As respostas bem-sucedidas de checkpoint e alterações
incrementais incluem Cache-Control: no-store.

## 7. Segurança dos cursores

Os cursores V2 utilizam AES-256-GCM.

| Componente | Tamanho |
|---|---|
| Versão | 1 byte |
| Nonce aleatório | 12 bytes |
| UUID encriptado | 16 bytes |
| Sequência encriptada | 8 bytes |
| Authentication tag | 16 bytes |
| Total binário | 53 bytes |
| Base64URL sem padding | 71 caracteres |

A chave AES é derivada de JWT_SECRET_KEY através
de HMAC-SHA256 com um contexto específico.

Contexto de derivação:

    VCCChat:sync-cursor:v2:key

Garantias:

- Confidencialidade do UUID e da sequência interna.
- Autenticação criptográfica do conteúdo.
- Validação da associação ao utilizador autenticado.
- Rejeição de cursores adulterados.
- Rejeição de formatos Base64 não canónicos.
- Rejeição de cursores V1 e V2.
- Invalidação dos cursores após rotação da chave JWT.

Cada emissão utiliza um nonce aleatório.

Dois cursores diferentes podem representar exatamente
a mesma posição lógica.

O cliente deve tratar o cursor como uma string opaca.

Não deve interpretar, ordenar, modificar ou comparar
cursores para determinar a progressão da sincronização.

A segurança depende de uma chave JWT forte, persistente
e da não reutilização de nonces com a mesma chave.

A encriptação dos cursores não constitui encriptação
ponta a ponta das mensagens.

## 8. Permissões e privacidade

Os eventos são filtrados de acordo com as permissões
e os limites de participação do utilizador.

Quando um participante é removido:

- Pode receber o evento da sua própria remoção.
- Deixa de receber novos eventos não autorizados.
- Deve invalidar a conversa na sua cache local.

Quando um participante é novamente adicionado:

- Deve recuperar o estado atualmente autorizado.
- Não deve assumir continuidade da participação anterior.

A autorização dos administradores para alterar membros
é verificada após aquisição do bloqueio de escrita SQLite.

O bloqueio permanece até ao commit ou rollback.

A eliminação de informação anteriormente armazenada
num dispositivo depende da cooperação desse cliente.

## 9. Atomicidade

Os dados funcionais, os eventos incrementais e a
atualização da sequência global pertencem à mesma
transação.

Em caso de rollback:

- Não devem permanecer alterações funcionais parciais.
- Não devem permanecer eventos incrementais da operação.
- A sequência persistida deve permanecer consistente.
- Não devem ser publicadas notificações WebSocket
  referentes à operação revertida.

Os testes de integração validam estas propriedades
através de falhas introduzidas nas bases de dados
temporárias.

## 10. Retenção de eventos

Configuração predefinida:

| Variável | Valor |
|---|---|
| VCCCHAT_SYNC_RETENTION_ENABLED | true |
| VCCCHAT_SYNC_RETENTION_DAYS | 30 |
| VCCCHAT_SYNC_CLEANUP_INTERVAL_SECONDS | 3600 |
| VCCCHAT_SYNC_CLEANUP_BATCH_SIZE | 1000 |
| VCCCHAT_SYNC_CLEANUP_MAX_BATCHES | 10 |

O worker de retenção remove prefixos expirados da
sequência global em lotes transacionais.

A remoção de eventos e a atualização do limite mínimo
são efetuadas na mesma transação.

Um cursor anterior ao limite mínimo é rejeitado
com HTTP 410.

Um cursor correspondente ao limite mínimo
continua válido.

O período de retenção é um objetivo de limpeza,
não uma garantia de eliminação num instante exato.

A capacidade de limpeza depende do volume de eventos,
da configuração e dos recursos disponíveis.

## 11. Tratamento de erros da base de dados

As exceções SQLAlchemy não tratadas pelos serviços
são processadas por um handler HTTP centralizado.

Resposta:

    {
        "detail": "Internal database error"
    }

Código HTTP: 500

Cabeçalho:

    Cache-Control: no-store

O handler não inclui instruções SQL, parâmetros,
credenciais ou conteúdo das mensagens na resposta.

Os conflitos de negócio existentes mantêm HTTP 409.

Os testes de recuperação HTTP validam a continuidade
dos pedidos após falhas, com keep-alive ativo.

Não é garantida a manutenção permanente de uma
ligação TCP perante todos os erros de transporte.

## 12. Orientação para integração do cliente

Esta secção estabelece as bases para a Fase 6.3.

### 12.1. Sincronização inicial

1. Autenticar o utilizador.
2. Obter um checkpoint incremental.
3. Obter as conversas através da sincronização REST.
4. Obter as mensagens e estados autorizados.
5. Processar alterações incrementais desde o checkpoint.
6. Repetir enquanto has_more for true.
7. Guardar o cursor após processamento bem-sucedido.

O checkpoint deve ser obtido antes da sincronização
REST inicial, para permitir recuperar alterações
ocorridas durante essa sincronização.

A aplicação dos eventos deve ser idempotente.

O cliente deve consultar o estado autorizado atual
quando necessário, evitando reverter dados mais recentes
com base em notificações antigas.

### 12.2. Reconexão

1. Restabelecer a autenticação, se necessário.
2. Restabelecer a ligação WebSocket.
3. Utilizar o último cursor guardado.
4. Obter e processar alterações incrementais.
5. Continuar enquanto has_more for true.
6. Persistir o cursor após cada página aplicada.

O indicador has_more=false significa que não existem
mais eventos nessa leitura, não que novos eventos
não possam surgir imediatamente depois.

As notificações WebSocket não devem provocar avanços
arbitrários do cursor incremental.

### 12.3. Persistência local

A aplicação dos eventos de uma página e a gravação
do novo cursor devem, idealmente, ocorrer na mesma
transação da base de dados local do cliente.

Se o processamento falhar, deve ser preservado
o cursor anterior.

### 12.4. Recuperação de cursor expirado

A recuperacao automatica aplica-se a SyncCursorError:

- GET /sync/changes.
- HTTP 400: Invalid synchronization cursor.
- HTTP 410: Synchronization cursor expired.

Um erro HTTP generico nao inicia recuperacao.

O cliente recolhe um novo checkpoint e snapshot completo.

A cache anterior e preservada ate a substituicao atomica
da cache e do checkpoint, com validacao da revisao esperada.

A sincronizacao incremental e retomada depois do commit.

E permitida uma recuperacao por chamada de incremental_sync().

Uma segunda rejeicao e propagada.

incremental_sync_page() nao inicia recuperacao integral.

Consultar [SEC-001](SEC-001-v0.0.5.md) para o contrato atual.

## 13. Persistência e WebSockets

A sincronização incremental é o mecanismo persistente
de recuperação de alterações.

As notificações WebSocket constituem um mecanismo
de comunicação em tempo real de entrega best effort.

Uma notificação pode não chegar ao cliente devido
a desconexão, reinício ou falha de transporte.

A publicação WebSocket não substitui a sincronização
incremental nem constitui uma garantia de entrega
exatamente uma vez.

## 14. Testes automatizados

Cobertura:

- Migrações Alembic.
- Modelo de dados e eventos.
- Cursores AES-256-GCM.
- Schemas e validação.
- Checkpoint e feed incremental.
- Paginação.
- Permissões e alterações de participantes.
- Retenção e expiração.
- Worker de limpeza.
- Atomicidade e rollback.
- Concorrência mista.
- Bloqueio de autorização.
- Persistência após reinício.
- Atomicidade WebSocket.
- Recuperação HTTP keep-alive.

Última regressão integral V1:

    463 testes aprovados

Regressão integral V2 executada em 2026-12-09:

    490 testes aprovados
    0 testes falhados
    Tempo: 1509.77 segundos (25m 09s)

Validações adicionais:

- Integridade SQLite: OK.
- Git diff check: OK.
- Alembic head: c62a4f901bde.
- Serviço de produção v0.0.4.1: ativo e saudável.

## 15. Limitações e trabalho futuro

- Contrato definitivo de reconexão do cliente.
- Revisão adicional de segurança e privacidade.
- Revisão da exposição de cursores nos access logs.
- Avaliação de contenção e desempenho SQLite.
- Avaliação de cenários de encerramento abrupto.
- Suporte futuro para múltiplos workers.
- Avaliação da publicação distribuída de eventos.
- Aplicações cliente.
- Cloudflare Tunnel.
- Encriptação ponta a ponta.

A implementação atual mantém SQLite e um worker Uvicorn.

A utilização de múltiplos workers necessita de uma
revisão da arquitetura de distribuição WebSocket.

## 16. Referências

- Server/api/sync.py
- Server/api/error_handlers.py
- Server/models/sync_change.py
- Server/models/sync_state.py
- Server/schemas/sync.py
- Server/security/sync_cursor.py
- Server/services/sync_changes.py
- Server/services/sync_feed.py
- Server/services/sync_retention.py
- Server/services/sync_retention_worker.py
- tests/test_sync_*.py
- scripts/run_tests.sh
