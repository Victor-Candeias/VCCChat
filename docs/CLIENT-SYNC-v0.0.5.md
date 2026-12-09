# VCCChat - Contrato de sincronização do cliente

## 1. Identificação

- Versão: v0.0.5
- Fase: 6.3
- Ponto: 57
- Data: 2026-12-09
- Estado: Contrato definido; cliente base implementado
- Cliente de referência: Python 3.13
- Persistência local: SQLite
- Plataforma futura: Android

## 2. Princípios fundamentais

REST constitui a fonte de verdade do estado autorizado.

WebSocket constitui um mecanismo de notificação
em tempo real com entrega best effort.

O feed incremental persistente constitui o mecanismo
de recuperação de alterações.

O cliente não deve depender exclusivamente do WebSocket
para manter a consistência dos dados locais.

## 3. Estados do cliente

- DISCONNECTED
- AUTHENTICATING
- CONNECTING
- SYNCHRONIZING
- ONLINE
- RECONNECTING
- RESYNC_REQUIRED
- AUTH_REQUIRED
- STOPPED

ONLINE representa a conclusão da sincronização
até à última leitura, não uma garantia de que
não existam novas alterações no servidor.

## 4. Sincronização inicial

1. Autenticar o utilizador.
2. Identificar a conta autenticada.
3. Estabelecer o WebSocket.
4. Iniciar a receção independente de notificações.
5. Obter o checkpoint incremental.
6. Recuperar todas as páginas de conversas.
7. Recuperar todas as páginas de mensagens e estados.
8. Reconciliar integralmente a cache local.
9. Persistir os dados e o checkpoint atomicamente.
10. Recuperar alterações incrementais.
11. Continuar enquanto has_more for true.
12. Processar notificações pendentes.
13. Transitar para ONLINE.

O checkpoint deve ser obtido antes da leitura
do estado REST paginado.

A paginação REST não constitui um snapshot
transacional global do servidor.

As alterações concorrentes devem ser recuperadas
através do feed incremental.

## 5. Reconexão

1. Preservar o último cursor confirmado.
2. Validar ou renovar a autenticação.
3. Restabelecer a ligação WebSocket.
4. Aguardar connection.established.
5. Confirmar a identidade do utilizador.
6. Recuperar alterações desde o cursor persistido.
7. Aplicar cada página atomicamente.
8. Processar notificações pendentes.
9. Transitar para ONLINE.

O cliente não deve obter um novo checkpoint
durante uma reconexão incremental normal.

## 6. Cursores

Os cursores incrementais V2 são strings opacas.

O cliente não deve:

- Descodificar o cursor.
- Alterar o cursor.
- Ordenar cursores.
- Comparar cursores para determinar progressão.
- Derivar um cursor a partir de eventos WebSocket.

Cursores diferentes podem representar a mesma posição.

O next_cursor devolvido pelo servidor deve ser
persistido após aplicação bem-sucedida da página,
mesmo quando items estiver vazio.

Os cursores de paginação REST são independentes
dos cursores incrementais.

## 7. Atomicidade local

A aplicação dos dados de uma página e a gravação
do next_cursor devem pertencer à mesma transação
SQLite local.

Em caso de falha:

- Executar rollback.
- Preservar o cursor anteriormente confirmado.
- Permitir nova leitura da mesma página.
- Não confirmar alterações parcialmente aplicadas.

As operações devem ser idempotentes.

## 8. Eventos incrementais

Eventos atualmente suportados:

- conversation.created
- conversation.member_added
- conversation.member_removed
- message.created
- message.delivered
- message.read
- message.deleted

Os eventos representam alterações ao estado.

O cliente deve recuperar o estado autorizado atual
através de REST quando necessário.

Não deve reconstruir mensagens através de dados
inexistentes no evento incremental.

Notificações antigas não devem substituir dados
mais recentes obtidos através de REST.

## 9. WebSocket

Endpoint:

    /api/v1/ws

Autenticação:

    Authorization: Bearer <access_token>

O cliente deve confirmar connection.established
antes de iniciar a recuperação incremental.

As notificações WebSocket devem sinalizar
a necessidade de sincronização.

Não devem avançar o cursor incremental.

O event_id WebSocket não corresponde à sequência
persistente do feed incremental.

O cliente deve responder ao heartbeat de aplicação:

    {"type":"pong","data":{"ping_id":"<received-id>"}}

A resposta deve conter o ping_id recebido.

A receção WebSocket e o heartbeat não devem ficar
bloqueados durante operações REST ou SQLite.

## 10. Concorrência

Deve existir um único synchronization engine
ativo por conta e armazenamento local.

Notificações recebidas durante a sincronização
devem desencadear uma nova leitura quando necessário.

A sinalização não deve perder alterações ocorridas
entre a conclusão da última leitura e a transição
para ONLINE.

O cliente deve efetuar sincronizações periódicas,
mesmo com WebSocket ligado.

A sincronização periódica permite recuperar eventos
sem notificação WebSocket correspondente.

## 11. Reconexão automática

Configuração inicial proposta:

- Atraso inicial: 1 segundo.
- Atraso máximo: 30 segundos.
- Backoff exponencial com jitter.
- Sincronização periódica: 30 segundos.
- Timeout HTTP: 15 segundos.

Os valores devem ser configuráveis.

O encerramento voluntário deve cancelar
as tentativas de reconexão.

O backoff deve ser reiniciado após recuperação
bem-sucedida da ligação e sincronização.

## 12. Autenticação

HTTP 401 e WebSocket 4401 devem desencadear
a recuperação da autenticação.

A renovação de tokens deve ser serializada.

O refresh token devolvido pelo servidor substitui
o refresh token anterior.

Após renovação deve ser restabelecido o WebSocket
com o novo access token.

A autenticação definitivamente inválida deve
conduzir ao estado AUTH_REQUIRED.

O cliente não deve repetir indefinidamente
credenciais rejeitadas.

## 13. Cursores inválidos ou expirados

HTTP 400 no endpoint incremental:

- Invalidar o cursor.
- Iniciar reconciliação integral.

HTTP 410:

- Invalidar o cursor expirado.
- Iniciar reconciliação integral.

A recuperação deve:

1. Obter novo checkpoint.
2. Recuperar todo o estado atualmente autorizado.
3. Remover dados que deixaram de estar autorizados.
4. Persistir atomicamente os dados e checkpoint.
5. Recuperar alterações posteriores ao checkpoint.

O novo checkpoint não deve ser confirmado
antes de a reconciliação integral terminar.

## 14. Permissões

A remoção do próprio utilizador de uma conversa
deve invalidar a cache dessa conversa.

Uma nova participação deve desencadear
uma recuperação integral da conversa.

O cliente não deve assumir continuidade entre
diferentes períodos de participação.

HTTP 404 na sincronização de mensagens de uma
conversa deve invalidar os dados locais associados.

Quando existe remoção seguida de nova participação,
a cache deve ser reconstruída exclusivamente
a partir do estado atualmente autorizado.

## 15. Segurança local

Os dados e cursores devem ser isolados por servidor
e utilizador autenticado.

Uma mudança de conta não deve reutilizar dados
ou cursores pertencentes à conta anterior.

Tokens e cursores não devem aparecer nos logs.

As mensagens não devem ser incluídas nos logs
de diagnóstico por defeito.

O acesso externo deve utilizar HTTPS e WSS.

O ambiente de testes pode utilizar HTTP e WS
exclusivamente no endereço loopback.

SQLite local não implica encriptação em repouso.

A proteção de credenciais persistentes deverá
ser definida para cada plataforma.

## 16. Testes obrigatórios

- Sincronização inicial.
- Paginação inicial e incremental.
- Páginas incrementais vazias.
- Reconexão com alterações pendentes.
- Notificações duplicadas.
- Notificações perdidas.
- Alterações sem notificação WebSocket.
- Eventos durante sincronização inicial.
- Eventos durante reconexão.
- Heartbeat durante sincronização.
- Falha antes da confirmação local.
- Rollback e repetição da página.
- Reinício do cliente.
- Reinício do servidor.
- Renovação de access token.
- Rotação de refresh token.
- Cursor inválido.
- Cursor expirado.
- Remoção de participantes.
- Nova participação.
- Isolamento entre utilizadores.
- Encerramento voluntário.

## 17. Ambiente de referência

O cliente de referência será desenvolvido
independentemente dos módulos internos do servidor.

Os testes de integração devem utilizar:

    http://127.0.0.1:8001
    ws://127.0.0.1:8001/api/v1/ws

O serviço de produção na porta 8000 não deve
ser utilizado pelos testes automatizados.

A migração atual do servidor mantém-se:

    c62a4f901bde

## 18. Referências

- docs/SYNC-v0.0.5.md
- Server/api/sync.py
- Server/api/websocket.py
- Server/schemas/sync.py
- Server/services/sync.py
- Server/services/sync_feed.py
- Server/realtime/events.py
- Server/realtime/heartbeat.py

## 19. Progresso da implementação

### Ponto 57 - Contrato de sincronização

Estado: Concluído.

### Ponto 58 - Estrutura do cliente de referência

Estado: Implementado e validado.

Componentes:

- Client/__init__.py
- Client/__main__.py
- Client/config.py
- Client/state.py
- requirements-client.txt
- tests/client/test_config.py
- tests/client/test_state.py

Validações realizadas em 2026-12-09:

- Testes do cliente: 95 aprovados.
- Testes falhados: 0.
- Tempo de execução: 0.74 segundos.
- Recolha integral: 585 testes.
- Erros de recolha: 0.
- Tempo de recolha: 3.67 segundos.
- Integridade SQLite: OK.
- Compilação Python: OK.
- Alembic head: c62a4f901bde.
- Produção v0.0.4.1: ativa e saudável.

A regressão integral dos 585 testes permanece pendente.

### Ponto 59 - Persistência local SQLite

Estado: Pendente.
