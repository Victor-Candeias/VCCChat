# VCCChat - Contrato de sincronização do cliente

> **Contrato atualizado - SEC-001**
>
> A recuperacao automatica de cursores esta implementada.
> A cache anterior permanece ate a substituicao atomica.
> Os registos historicos que indicam a recuperacao como
> pendente referem-se a etapas anteriores.
>
> Consultar [SEC-001](SEC-001-v0.0.5.md).

## 1. Identificação

- Versão: v0.0.5
- Fase: 6.3
- Ponto: 57
- Data: 2026-12-09
- Estado: Contrato definido; cliente base e autenticação implementados
- Cliente de referência: Python 3.13
- Persistência local: SQLite
- Plataformas futuras: Desktop Windows/Linux e Android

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

Estado: Implementado e validado.

Componentes:

- Client/storage.py
- tests/client/test_storage.py
- tests/client/test_storage_accounts.py
- tests/client/test_storage_conversations.py
- tests/client/test_storage_messages.py
- tests/client/test_storage_cursors.py
- tests/client/test_storage_atomic.py
- tests/client/test_storage_recovery.py

Validações realizadas em 2026-12-09:

- Infraestrutura SQLite: 9 testes.
- Gestão de contas: 14 testes.
- Gestão de conversas: 23 testes.
- Gestão de mensagens: 20 testes.
- Gestão de cursores: 16 testes.
- Transações atómicas: 18 testes.
- Recuperação e concorrência: 8 testes.
- Total de novos testes: 108.
- Total de testes do cliente: 203 aprovados.
- Tempo de execução: 23.37 segundos.
- Recolha integral: 693 testes.
- Erros de recolha: 0.
- Tempo de recolha: 3.78 segundos.
- Integridade SQLite: OK.
- Alembic head do servidor: c62a4f901bde.
- Produção v0.0.4.1: ativa e saudável.

A regressão integral dos 693 testes permanece pendente.

### Ponto 60 - Sincronização inicial completa

Estado: Implementado e validado por testes automatizados.

#### Ponto 60.1 - Cliente HTTP REST assíncrono

Estado: Implementado e validado por testes automatizados.

Componentes:

- Client/rest.py
- tests/client/test_rest.py

Validações realizadas em 2026-12-09:

- Novos testes REST: 36 aprovados.
- Tempo dos testes REST: 0.67 segundos.
- Total de testes do cliente: 239 aprovados.
- Testes falhados: 0.
- Tempo da suite do cliente: 23.31 segundos.
- Recolha integral: 729 testes.
- Erros de recolha: 0.
- Tempo de recolha: 3.83 segundos.
- Integridade SQLite: OK.
- Compilação Python: OK.
- Validação de dependências: OK.
- Alembic head do servidor: c62a4f901bde.
- Produção v0.0.4.1: ativa e saudável.

Os testes REST utilizam um transporte HTTP simulado.

A integração REST de autenticação foi posteriormente
validada no ponto 60.2.

A integração do motor de sincronização foi posteriormente
validada no ponto 60.3.

#### Ponto 60.2 - Autenticação e gestão de sessões

Estado: Implementado e validado por testes automatizados.

Componentes:

- Client/auth.py
- Client/rest.py
- tests/client/test_auth_models.py
- tests/client/test_auth.py
- tests/client/test_auth_integration.py

Validações realizadas em 2026-12-09:

- Modelos de autenticação: 25 testes.
- Serviço AuthClient: 13 testes.
- Associação à conta SQLite: 7 testes.
- Robustez e cancelamento: 8 testes.
- Integração REST real: 10 testes.
- Reforço de segurança: 3 testes.
- Total de novos testes: 66.
- Regressão REST e autenticação: 92 testes aprovados.
- Regressão SQLite: 108 testes aprovados.
- Regressão completa do cliente: 305 testes aprovados.
- Tempo da regressão do cliente: 47.99 segundos.
- Recolha integral: 795 testes.
- Erros de recolha: 0.
- Tempo de recolha: 3.91 segundos.
- Integridade SQLite: OK.
- Compilação Python: OK.
- Validação de dependências: OK.
- Alembic head do servidor: c62a4f901bde.
- Produção v0.0.4.1: ativa e saudável.

Os testes de integração utilizaram exclusivamente
o servidor temporário na porta 8001.

O PID do serviço de produção manteve-se inalterado.

A regressão global dos 795 testes permanece pendente.

#### Ponto 60.3 - Motor de sincronização inicial

Estado: Implementado e validado por testes automatizados.

O motor utiliza a sessão autenticada, a conta local,
o transporte REST e as operações atómicas de persistência.

Componentes:

- Client/sync.py
- Client/sync_models.py
- Client/auth.py
- Client/storage.py
- tests/client/test_sync.py
- tests/client/test_sync_models.py
- tests/client/test_sync_integration.py

Resultados de 2026-12-09:

- 209 novos testes.
- 8 testes de integração real da sincronização.
- 514 testes do cliente aprovados.
- 1004 testes globais recolhidos sem erros.
- Regressão integral do servidor e cliente pendente.

A implementação técnica encontra-se na secção 24.

### Ponto 61 - Motor de sincronização incremental

Estado: concluído.

- Modelos e validação dos eventos incrementais.
- Recuperação autenticada do feed REST.
- Reconciliação seletiva de conversas e mensagens.
- Persistência atómica por página.
- Recuperação após falhas e cancelamento.
- Proteção contra conflitos de revisão.
- Isolamento entre contas e servidores.
- 292 testes unitários incrementais aprovados.
- 14 testes de integração incremental real aprovados.
- 306 novos testes aprovados.
- Regressão integral do cliente: 820 testes aprovados.
- Recolha global: 1310 testes identificados.

A descrição técnica da implementação encontra-se
na secção 25 deste documento.

### Roadmap restante da Fase 6.3

O motor incremental do ponto 61 está implementado.
A sua integração com o controlador automático do cliente
continua dependente dos pontos seguintes.

| Ponto | Descrição | Estado |
|---|---|---|
| 61 | Sincronização incremental | Concluído |
| 62 | WebSocket e heartbeat | Pendente |
| 63 | Reconexão automática e backoff | Pendente |
| 64 | Renovação de tokens JWT | Pendente |
| 65 | Recuperação de cursores inválidos e expirados | Pendente |
| 66 | Reconciliação de permissões e participantes | Pendente |
| 67 | Testes de desconexão, concorrência e recuperação | Pendente |
| 68 | Regressão integral | Pendente |
| 69 | Documentação e conclusão da Fase 6.3 | Pendente |

## 20. Persistência local SQLite

### 20.1. Identificação da base de dados

- Motor: SQLite.
- Acesso assíncrono: aiosqlite.
- Application ID: 0x56434348.
- Schema version: 2.
- Foreign keys: ativas.
- Permissões de novos ficheiros em Linux: 0600.
- Base de dados independente da base de dados do servidor.

Bases de dados incompatíveis são rejeitadas.

Não existe migração automática do schema local V1 para V2.

### 20.2. Modelo de dados

- local_accounts: identidade local por servidor e utilizador.
- local_sync_state: cursor de sincronização confirmado.
- local_conversations: conversas autorizadas.
- local_messages: mensagens e tombstones.
- local_message_status: estados de entrega e leitura.

A revisão persistente sync_revision é armazenada
na tabela local_accounts.

Os objetos recebidos da API são armazenados em JSON,
com identificadores relacionais em colunas próprias.

As eliminações de dados dependentes utilizam
foreign keys com ON DELETE CASCADE.

### 20.3. Identidade e isolamento

Cada conta local é identificada pela combinação
server_url e user_id.

Os UUID são normalizados.

Os dados e cursores são isolados por account_id.

A eliminação e recriação de uma conta gera um novo
identificador local, invalidando checkpoints anteriores.

A eliminação local não elimina a conta no servidor.

### 20.4. Checkpoint local

O objeto SyncCheckpoint contém:

- account_id
- cursor
- revision

O cursor permanece opaco e não é descodificado.

A revisão local não representa uma posição no servidor.

A combinação do cursor e revisão permite rejeitar
checkpoints desatualizados, incluindo o problema ABA.

O checkpoint esperado deve ser obtido antes da recolha
dos dados REST.

### 20.5. Operações atómicas

Métodos principais:

- get_checkpoint()
- apply_full_snapshot()
- apply_incremental_page()
- invalidate_cursor()

A sincronização completa substitui a cache da conta.

A sincronização incremental substitui os snapshots
completos das conversas afetadas e elimina as conversas
que deixaram de estar autorizadas.

Os dados, cursor e revisão são confirmados na mesma
transação SQLite.

As páginas vazias também confirmam o novo cursor.

Uma falha antes do commit preserva o estado anterior.

### 20.6. Recuperação e concorrência

Cenários validados:

- Sincronizações concorrentes.
- Conflitos entre sincronização e invalidação.
- Cancelamento de tarefas assíncronas.
- Rollback após atualização do cursor.
- Terminação abrupta antes do commit.
- Terminação abrupta depois do commit.
- Persistência após reabertura da base de dados.
- Isolamento entre contas e servidores.

A revisão persistente complementa o mecanismo CAS.

### 20.7. Limitações e responsabilidades do motor

A base de dados local ainda não é encriptada.

A eliminação lógica de dados da cache não garante
a eliminação física segura de todos os bytes no disco.

A persistência de tokens não está implementada.

A invalidação deve receber sempre o cursor e revisão
esperados para assegurar proteção contra ABA.

Os métodos individuais de armazenamento não devem
ser utilizados para aplicar páginas de sincronização.

Os checkpoints são locais à respetiva base de dados
e conta. Não devem ser transferidos entre caches.

A coordenação das tarefas de sincronização por conta
será implementada no motor de sincronização.

Os snapshots devem ser completos e recolhidos
através da API REST autenticada.

Os testes de terminação de processos não simulam
falhas físicas de energia ou do dispositivo de armazenamento.

O transporte HTTP REST está implementado.

A integração do motor de sincronização com REST,
WebSocket e as aplicações gráficas permanece pendente.

## 21. Cliente HTTP REST assíncrono

### 21.1. Implementação

- Módulo: Client/rest.py.
- Classe principal: RestClient.
- Biblioteca HTTP: HTTPX.
- Implementação independente do servidor e da GUI.
- Ciclo de vida assíncrono através de async with.
- Encerramento explícito através de aclose().

### 21.2. Operações disponíveis

- get(path, access_token=None, params=None)
- post(path, payload, access_token=None)
- aclose()

Os caminhos são relativos à API configurada.

Os parâmetros de consulta são fornecidos separadamente.

As respostas HTTP bem-sucedidas devem conter
um objeto JSON válido.

### 21.3. Segurança do transporte

- Validação de certificados TLS ativa.
- Redirecionamentos HTTP automáticos desativados.
- Configuração automática de proxies desativada.
- Validação de caminhos REST.
- Rejeição de URLs externas e path traversal.
- Validação de tokens Bearer.
- Proteção contra injeção de cabeçalhos.
- Mensagens de erro sem corpos de resposta HTTP.
- Rejeição de constantes JSON não normalizadas.

A configuração independente do cliente controla
o endereço do servidor e os timeouts.

A propriedade pública RestClient.config é apenas
de leitura, evitando a substituição acidental
da configuração durante o ciclo de vida do transporte.

### 21.4. Gestão de erros

Hierarquia de exceções:

- RestError
  - RestTransportError
    - RestTimeoutError
  - RestProtocolError
  - RestHTTPError

RestHTTPError disponibiliza o código de estado HTTP
e o cabeçalho Retry-After, quando presente.

O transporte REST não repete automaticamente pedidos.

A política de repetição e recuperação será definida
pelo motor de sincronização.

### 21.5. Testes automatizados

Os 36 testes REST utilizam httpx.MockTransport.

Cobertura:

- Pedidos GET e POST.
- Cabeçalhos de autenticação.
- Parâmetros de consulta.
- Configuração de timeouts.
- Erros HTTP e de transporte.
- Respostas JSON inválidas.
- Redirecionamentos.
- Caminhos REST inválidos.
- Tokens inválidos.
- Ciclo de vida do cliente.
- Encerramento após exceções.

A utilização de um transporte simulado não substitui
os testes de integração contra o servidor isolado.

### 21.6. Limitações atuais

- Autenticação de alto nível implementada no ponto 60.2.
- Renovação automática de JWT ainda não implementada.
- Backoff e repetição automática ainda não implementados.
- Validação dos schemas de sincronização pendente.
- Motor de sincronização inicial pendente.
- Integração WebSocket pendente.
- Integração REST de autenticação validada.
- Integração REST do motor de sincronização pendente.

## 22. Arquitetura das aplicações cliente

### 22.1. Núcleo funcional Python

O cliente Python não é exclusivamente um cliente
de referência para testes.

Constitui o núcleo funcional reutilizável da futura
aplicação VCCChat Desktop.

Responsabilidades:

- Configuração.
- Gestão de estados.
- Autenticação e sessões.
- Comunicação HTTP REST.
- Comunicação WebSocket.
- Sincronização inicial e incremental.
- Reconexão automática.
- Renovação de tokens.
- Persistência local SQLite.
- Recuperação após falhas.

Estas responsabilidades devem permanecer independentes
da interface gráfica.

### 22.2. VCCChat Desktop

Plataformas inicialmente previstas:

- Windows.
- Linux.

Tecnologia gráfica planeada:

- Python.
- PySide6.
- Qt.

A interface gráfica deverá consumir as operações
disponibilizadas pelo núcleo funcional.

O núcleo funcional não deverá importar PySide6
nem depender de componentes gráficos.

As operações de rede e armazenamento não deverão
bloquear a interface gráfica.

### 22.3. VCCChat Android

A aplicação Android será desenvolvida separadamente.

O contrato REST, o protocolo WebSocket e o cliente
Python servirão como referência funcional.

A implementação Android não ficará dependente
da execução do cliente Python.

### 22.4. Estado da implementação

A interface gráfica Desktop e a aplicação Android
são funcionalidades futuras.

A prioridade atual é concluir e validar o núcleo
funcional Python durante a Fase 6.3.


## 23. Autenticação e gestão de sessões

### 23.1. Implementação

- Módulo: Client/auth.py.
- Classe principal: AuthClient.
- Transporte: RestClient.
- Persistência opcional: LocalStorage.
- Implementação independente do servidor e da GUI.
- Operações assíncronas.
- Serialização de login e logout através de asyncio.Lock.

O AuthClient utiliza a configuração do RestClient
para determinar o servidor e o armazenamento local.

### 23.2. Modelos de autenticação

SessionTokens:

- access_token
- refresh_token
- token_type
- expires_in
- expires_at

A expiração é calculada a partir do relógio monotónico
e do instante de início do pedido de autenticação.

O cálculo é conservador e não depende de alterações
posteriores do relógio de calendário do sistema.

AuthenticatedUser:

- id
- username
- email
- display_name
- is_active
- created_at

O UUID do utilizador é validado e normalizado.

AuthSession:

- server_url
- user
- tokens
- account_id

Os modelos são dataclasses imutáveis.

Os tokens e outros campos sensíveis são excluídos
das representações textuais dos modelos.

### 23.3. Interface pública

    AuthClient(rest, persist_local_account=False)

    await auth.login(username, password)
    await auth.logout()

    auth.session
    auth.is_authenticated

A operação login devolve uma AuthSession.

A operação logout devolve True quando a revogação
é confirmada pelo servidor e False quando não existe
uma sessão local.

Uma falha de revogação remota é comunicada
através de uma exceção.

A propriedade is_authenticated representa o estado
local e a validade temporal do access token.

Não garante que a sessão continue válida no servidor.

### 23.4. Fluxo de login

1. Validar as credenciais.
2. Enviar POST /auth/login.
3. Validar a resposta de autenticação.
4. Verificar a expiração do access token.
5. Obter GET /users/me.
6. Confirmar a identidade do utilizador.
7. Associar a conta SQLite quando configurado.
8. Confirmar novamente a expiração do token.
9. Disponibilizar a sessão autenticada.

Os caminhos apresentados são relativos a /api/v1.

A sessão não é publicada antes de terminar
a validação da identidade e da conta local.

O cliente rejeita um novo login quando já existe
uma sessão local, mesmo que o access token tenha expirado.

### 23.5. Associação à conta SQLite

A integração é ativada através de:

    AuthClient(rest, persist_local_account=True)

A identificação da conta utiliza:

- Endereço do servidor.
- UUID confirmado do utilizador.

O account_id identifica a conta na base de dados local.

Uma conta previamente existente é reutilizada.

O novo login não elimina conversas, mensagens
ou checkpoints anteriormente persistidos.

O logout preserva a cache local.

A futura aplicação deverá impedir o acesso
a dados de contas não autorizadas.

O schema SQLite V2 mantém-se inalterado.

### 23.6. Fluxo de logout

1. Adquirir o mecanismo de serialização.
2. Obter a sessão local.
3. Limpar a referência à sessão autenticada.
4. Enviar POST /auth/logout.
5. Validar a confirmação do servidor.

Uma falha de comunicação não restaura a sessão local.

A revogação no servidor permanece por confirmar
quando o pedido falha ou é cancelado.

A revogação bem-sucedida invalida os access e refresh
tokens associados à sessão no servidor.

Outras sessões do mesmo utilizador permanecem independentes.

### 23.7. Recuperação após falhas

São tratados os seguintes cenários:

- Credenciais inválidas.
- Respostas de autenticação inválidas.
- Identidade devolvida diferente da esperada.
- Utilizador inativo.
- Expiração do token durante o login.
- Falhas de armazenamento local.
- Cancelamento de tarefas assíncronas.
- Concorrência entre login e logout.
- Falhas de revogação remota.

Quando existe um access token estruturalmente válido,
o cliente tenta revogar uma sessão criada durante
um login que não foi concluído com sucesso.

Esta revogação é best effort e pode falhar.

Não existe repetição automática de credenciais.

### 23.8. Exemplo de utilização

    async with RestClient(config) as rest:

        auth = AuthClient(
            rest,
            persist_local_account=True
        )

        session = await auth.login(
            username,
            password
        )

        try:

            account_id = session.account_id

            # Utilizar a conta autenticada
            # no futuro motor de sincronização.

        finally:

            await auth.logout()

O transporte deve permanecer aberto durante
as operações que necessitam de comunicação REST.

A aplicação deve tratar explicitamente os erros
de autenticação, comunicação e armazenamento.

### 23.9. Testes automatizados

Distribuição dos 66 novos testes:

| Categoria | Testes |
|---|---:|
| Modelos de autenticação | 25 |
| Serviço AuthClient | 13 |
| Associação à conta SQLite | 7 |
| Robustez e cancelamento | 8 |
| Integração REST real | 10 |
| Reforço de segurança | 3 |
| Total | 66 |

Os testes unitários de comunicação utilizam
httpx.MockTransport.

Os testes de armazenamento utilizam bases de dados
SQLite temporárias.

Os testes de integração utilizam um servidor
real isolado em http://127.0.0.1:8001.

A execução dos testes de integração requer
o ambiente preparado por scripts/run_tests.sh.

Executar a regressão do cliente:

    ./scripts/run_tests.sh tests/client/ -q

Resultados de 2026-12-09:

- 305 testes do cliente aprovados.
- Tempo de execução: 47.99 segundos.
- 795 testes globais recolhidos sem erros.
- Tempo de recolha: 3.91 segundos.
- Integridade SQLite: OK.
- Produção v0.0.4.1: ativa e saudável.

### 23.10. Limitações e responsabilidades futuras

Os tokens são mantidos em memória.

Não existe persistência intencional de passwords
ou tokens no armazenamento SQLite do cliente.

A exclusão de campos do repr não impede a sua exposição
através de serialização, inspeção de memória, depuração
ou tracebacks que incluam variáveis locais.

A limpeza da referência à sessão não garante
a eliminação física dos tokens da memória.

A cache SQLite ainda não é encriptada.

O endereço configurado identifica o servidor localmente;
não constitui uma identidade criptográfica persistente
da instância do servidor.

A verificação do isolamento entre servidores utiliza
transporte HTTP simulado e SQLite real.

A renovação automática de tokens permanece reservada
para o ponto 64.

A recuperação automática perante HTTP 401 e
WebSocket 4401 será coordenada pelo motor do cliente.

A persistência segura de credenciais será definida
para cada plataforma.

O motor de sincronização e a interface gráfica
deverão respeitar o ciclo de vida da sessão autenticada.

Esta validação não constitui uma auditoria completa
de segurança.

## 24. Motor de sincronização inicial

### 24.1. Objetivo

O motor de sincronização inicial recupera as conversas,
mensagens e estados autorizados do utilizador autenticado.

Os dados recuperados são persistidos numa única transação
SQLite, juntamente com o checkpoint e a revisão local.

O núcleo funcional é independente da interface gráfica
Desktop e das implementações internas do servidor.

### 24.2. Componentes

| Componente | Responsabilidade |
|---|---|
| RestClient | Comunicação HTTP REST assíncrona |
| AuthClient | Identidade, sessão e associação à conta local |
| SyncPage | Validação de páginas REST |
| FullSnapshot | Dados completos aguardando persistência |
| SyncClient | Recolha e validação de dados REST |
| SyncEngine | Coordenação da sincronização autenticada |
| LocalStorage | Persistência SQLite atómica |
| SyncCheckpoint | Identificação da conta, cursor e revisão |

### 24.3. Contrato REST

O SyncClient utiliza os seguintes endpoints autenticados:

| Método | Endpoint |
|---|---|
| GET | /api/v1/sync/checkpoint |
| GET | /api/v1/sync/conversations |
| GET | /api/v1/sync/conversations/{conversation_id}/messages |

A paginação utiliza o tamanho configurado em
ClientConfig.page_size, entre 1 e 100.

Os cursores de checkpoint são opacos.
Não devem ser interpretados como números, nem ordenados
lexicograficamente para determinar progresso.

Os cursores de paginação de conversas e mensagens
são diferentes dos checkpoints de sincronização.

### 24.4. Validação das respostas

As respostas REST são validadas antes de serem
entregues ao armazenamento local.

São verificados:

- Campos obrigatórios.
- Tipos de dados.
- Identificadores UUID.
- Timestamps ISO.
- Limites de paginação.
- Ordenação e progressão das páginas.
- Correspondência dos cursores de continuação.
- Identificadores duplicados.
- Associação das mensagens à conversa correta.
- Associação dos estados à mensagem correta.
- Coerência dos estados de entrega e leitura.
- Ausência de conteúdo nas mensagens eliminadas.

Os timestamps utilizados na ordenação das mensagens
são normalizados para UTC durante a comparação.

Os valores originais validados são preservados
nos dados entregues à persistência.

### 24.5. Interface do SyncClient

    sync = SyncClient(rest)

    checkpoint = await sync.get_checkpoint(
        access_token=access_token
    )

    conversations = await sync.list_conversations(
        access_token=access_token
    )

    messages = await sync.list_messages(
        conversation_id=conversation_id,
        access_token=access_token
    )

    snapshot = await sync.collect_snapshot(
        access_token=access_token
    )

O SyncClient não gere sessões autenticadas,
não escreve no SQLite e não renova tokens.

### 24.6. Construção do snapshot

A recolha segue esta ordem:

1. Obter o checkpoint do servidor.
2. Recuperar todas as páginas de conversas.
3. Recuperar todas as páginas de mensagens de cada conversa.
4. Validar mensagens, estados e identificadores globais.
5. Construir o FullSnapshot.

O modelo contém:

    FullSnapshot(
        checkpoint_cursor=checkpoint_cursor,
        snapshots=[
            {
                "conversation": conversation,
                "messages": [
                    {
                        "message": message,
                        "statuses": statuses
                    }
                ]
            }
        ]
    )

A obtenção do checkpoint antes da recolha permite
recuperar posteriormente alterações ocorridas
durante a sincronização inicial.

O snapshot não corresponde necessariamente a uma
única transação de leitura do servidor.

### 24.7. Motor de sincronização

Exemplo de utilização dentro de uma função assíncrona:

    from Client.auth import AuthClient
    from Client.rest import RestClient
    from Client.sync import SyncEngine

    async with RestClient(config) as rest:

        auth = AuthClient(
            rest,
            persist_local_account=True
        )

        await auth.login(username, password)

        try:

            engine = SyncEngine(rest, auth)

            checkpoint = await engine.full_sync()

        finally:

            await auth.logout()

O SyncEngine requer uma sessão autenticada válida
e associada a uma conta SQLite local.

O transporte REST deve corresponder ao utilizado
na autenticação.

A operação full_sync devolve um SyncCheckpoint
com a conta local, o cursor confirmado e a revisão.

### 24.8. Persistência atómica

O SyncEngine executa as seguintes operações:

1. Adquirir a sessão autenticada protegida.
2. Confirmar a associação à conta SQLite.
3. Ler o checkpoint e a revisão atualmente persistidos.
4. Recolher o snapshot através do SyncClient.
5. Confirmar novamente a associação à conta local.
6. Verificar a validade temporal do access token.
7. Aplicar o snapshot através de apply_full_snapshot.
8. Devolver o checkpoint persistido.

A cache anterior não é substituída durante a
recolha REST.

Conversas ausentes do snapshot são removidas
durante a transação de reconciliação.

A persistência das conversas, mensagens, estados,
cursor e revisão é atómica.

A revisão persistente protege contra conflitos
concorrentes e situações ABA.

### 24.9. Concorrência e sessão autenticada

O método AuthClient.local_session utiliza o bloqueio
assíncrono da autenticação.

A sessão é capturada antes de aguardar pelo bloqueio
e novamente verificada após a sua aquisição.

Uma operação em espera é rejeitada quando
a sessão autenticada foi substituída.

A proteção abrange:

- Logout seguido de login do mesmo utilizador.
- Logout seguido de login de outro utilizador.
- Sincronizações concorrentes.
- Cancelamento de operações em espera.
- Remoção da conta local durante a recolha.

O bloqueio não é reentrante.

Não se deve executar login ou logout dentro
do contexto protegido por local_session.

O logout pode aguardar pela conclusão ou pelo
cancelamento da sincronização ativa.

A associação à sessão ocorre quando a operação
assíncrona começa a executar.

O futuro controlador da aplicação deverá também
impedir tarefas antigas de serem iniciadas após
uma mudança de utilizador.

### 24.10. Falhas e cancelamento

Falhas HTTP, erros de transporte, respostas inválidas
ou conflitos de revisão interrompem a sincronização.

Não são aplicados snapshots parciais.

Uma resposta HTTP 404 durante a recolha de mensagens
interrompe a sincronização completa.

A conversa não é interpretada automaticamente
como uma conversa vazia.

O cancelamento antes do COMMIT preserva a transação
anterior quando a nova transação ainda não foi confirmada.

O cancelamento depois do COMMIT pode deixar os novos
dados corretamente persistidos.

Uma exceção de cancelamento não garante rollback.

Em caso de resultado transacional incerto,
o controlador deverá consultar novamente o checkpoint
e a revisão persistidos antes de continuar.

### 24.11. Segurança e privacidade

Os access e refresh tokens permanecem em memória.

Os campos sensíveis dos modelos AuthSession,
SessionTokens, SyncPage, FullSnapshot e SyncCheckpoint
são excluídos das respetivas representações repr.

As validações de sessão e conta local reduzem
o risco de operações executadas no contexto errado.

A proteção por repr não impede exposição por:

- Serialização explícita.
- Inspeção de memória.
- Tracebacks com variáveis locais.
- Logging de pedidos e URLs.

A cache SQLite não é encriptada.

O logout não elimina automaticamente a cache local.

A futura interface deverá controlar a apresentação
dos dados em função da sessão e das permissões atuais.

### 24.12. Testes automatizados

Distribuição dos 209 novos testes do ponto 60.3:

| Categoria | Testes |
|---|---:|
| Modelos de sincronização | 104 |
| Obtenção do checkpoint | 18 |
| Paginação de conversas | 18 |
| Paginação de mensagens e estados | 27 |
| Construção de snapshots | 11 |
| Persistência atómica | 10 |
| Concorrência e recuperação | 8 |
| Cancelamento no limite do COMMIT | 2 |
| Integração real de sincronização | 8 |
| Reforço da segurança da sessão e checkpoint | 3 |
| Total | 209 |

Os testes unitários de comunicação utilizam
httpx.MockTransport.

Os testes do motor utilizam SQLite real e temporário.

Os oito testes de integração real validam:

1. Conta sem conversas.
2. Paginação de conversas e mensagens.
3. Estados de entrega.
4. Estados de leitura.
5. Mensagens eliminadas.
6. Isolamento entre contas.
7. Remoção de conversas após perda de permissões.
8. Recuperação de eventos posteriores ao checkpoint.

Executar a integração real:

    ./scripts/run_tests.sh tests/client/test_sync_integration.py -v

Executar a regressão integral do cliente:

    ./scripts/run_tests.sh tests/client/ -q

Recolher todos os testes:

    ./scripts/run_tests.sh tests/ --collect-only -q

### 24.13. Resultados da validação

Validação realizada em 2026-12-09:

| Validação | Resultado |
|---|---|
| Novos testes de segurança | 3 aprovados |
| Regressão SQLite | 108 aprovados |
| Regressão REST, autenticação e sincronização | 293 aprovados |
| Regressão integral do cliente | 514 aprovados |
| Tempo da regressão do cliente | 101.20 segundos |
| Testes do servidor recolhidos | 490 |
| Total global recolhido | 1004 |
| Tempo da recolha global | 4.15 segundos |
| Erros de recolha | 0 |
| Integridade SQLite | OK |
| Compilação Python | OK |
| Dependências | OK |
| Alembic head do servidor | c62a4f901bde |
| Produção v0.0.4.1 | Ativa e saudável |

O ambiente temporário utilizou exclusivamente
a porta 8001 e bases de dados isoladas.

O processo de produção manteve-se inalterado.

Neste marco histórico, a execução conjunta dos
1004 testes permanecia pendente.

A recolha global foi posteriormente atualizada
para 1310 testes no ponto 61.

A regressão integral conjunta permanece prevista
para o ponto 68.

### 24.14. Limitações e próximos passos

A sincronização inicial utiliza recolha sequencial
e mantém os snapshots completos em memória.

Ainda não existem limites globais de tamanho
dos snapshots ou duração da operação completa.

O checkpoint persistido permite recuperar alterações
posteriores através do feed incremental do servidor.

O motor de recuperação incremental encontra-se
implementado e validado no ponto 61.

A sua execução ainda é solicitada explicitamente
pelo controlador ou pela aplicação cliente.

A orquestração automática com WebSockets,
reconexão e renovação JWT permanece pendente.

A conclusão de full_sync não significa que
o cliente possa transitar diretamente para ONLINE.

Permanecem pendentes:

- Ponto 61: motor de sincronização incremental implementado e validado.
- Ponto 62: WebSockets e heartbeat.
- Ponto 63: reconexão e backoff.
- Ponto 64: renovação automática JWT.
- Ponto 65: recuperação de cursores inválidos ou expirados.
- Ponto 66: reconciliação de permissões e participantes.
- Ponto 67: testes de desconexão e recuperação.
- Ponto 68: regressão integral.
- Ponto 69: documentação final da Fase 6.3.

Esta validação não constitui uma auditoria completa
de segurança.

## 25. Motor de sincronização incremental

### 25.1. Objetivo

O motor incremental permite recuperar as alterações
posteriores ao último checkpoint persistido.

A implementação é independente da interface gráfica
e pode ser reutilizada pelo futuro VCCChat Desktop.

Não depende diretamente dos módulos internos do servidor.

### 25.2. Componentes

| Componente | Responsabilidade |
|---|---|
| Client/sync_models.py | Validação de eventos e páginas |
| Client/sync.py | Transporte lógico, reconciliação e motor incremental |
| Client/rest.py | Transporte HTTP autenticado |
| Client/auth.py | Sessão autenticada e bloqueio das operações |
| Client/storage.py | Persistência transacional e checkpoints |

Os componentes REST, autenticação e armazenamento
anteriormente implementados foram reutilizados.

### 25.3. Contrato do feed incremental

Endpoint autenticado:

    GET /api/v1/sync/changes

Parâmetros:

- cursor: checkpoint opaco obrigatório.
- limit: tamanho da página, entre 1 e 100.

A resposta contém:

- items: eventos incrementais.
- next_cursor: checkpoint opaco para a página seguinte.
- has_more: indicação de alterações adicionais.

Ao contrário da paginação das conversas e mensagens,
next_cursor permanece válido nas páginas terminais
e nas páginas sem eventos.

O cliente não descodifica nem ordena os cursores.

Dois cursores diferentes podem representar a mesma
posição lógica no feed.

### 25.4. Eventos suportados

| Evento | Significado |
|---|---|
| conversation.created | Conversa criada |
| conversation.member_added | Participante adicionado |
| conversation.member_removed | Participante removido |
| message.created | Mensagem criada |
| message.delivered | Entrega confirmada |
| message.read | Leitura confirmada |
| message.deleted | Mensagem eliminada |

Cada evento contém:

- event_type.
- conversation_id.
- message_id, quando aplicável.
- subject_user_id, quando aplicável.
- created_at.

O cliente valida identificadores, campos obrigatórios,
tipos de eventos e timestamps.

Os eventos não são tratados como snapshots completos.

### 25.5. Modelos incrementais

SyncChange representa um evento validado.

SyncChangesPage representa uma página validada
do feed incremental.

ReconciledPage contém os snapshots autorizados,
os identificadores das conversas a remover,
o próximo cursor e a indicação de continuação.

IncrementalPageResult contém o checkpoint confirmado
e a indicação de existência de mais páginas.

Os campos sensíveis são excluídos das representações
repr destes modelos.

### 25.6. Interface pública

Operações adicionais de SyncClient:

    get_changes(*, access_token, cursor)
    get_conversation(*, conversation_id, access_token)
    collect_conversation_snapshot(*, conversation_id, access_token)
    reconcile_page(*, page, access_token)

Operações de SyncEngine:

    full_sync()
    incremental_sync_page()
    incremental_sync(*, max_pages=1000)

incremental_sync_page processa uma página e devolve
IncrementalPageResult.

incremental_sync processa páginas até terminar o feed
e devolve o SyncCheckpoint persistido.

### 25.7. Reconciliação das conversas

A função affected_conversation_ids identifica
as conversas afetadas pelos eventos de uma página.

Identificadores repetidos são eliminados,
preservando a ordem da primeira ocorrência.

Para cada conversa afetada, o cliente:

1. Recupera a conversa atualmente autorizada.
2. Recupera todas as páginas das suas mensagens.
3. Valida mensagens e estados.
4. Constrói um snapshot completo.
5. Prepara a substituição seletiva da cache local.

Uma resposta HTTP 404 durante a recuperação
da conversa ou das suas mensagens determina
a remoção dessa conversa da cache.

Outros erros interrompem o processamento da página.

A reconciliação não modifica a base de dados
antes da persistência transacional.

### 25.8. Persistência incremental atómica

O método LocalStorage.apply_incremental_page
é utilizado para persistir cada página.

A mesma transação inclui:

- Substituição dos snapshots das conversas afetadas.
- Remoção das conversas que deixaram de estar acessíveis.
- Atualização do cursor.
- Incremento da revisão local.

O checkpoint esperado inclui conta, cursor e revisão.

Um conflito de revisão impede a aplicação de
dados recolhidos a partir de um estado desatualizado.

Conversas não afetadas permanecem inalteradas.

Mesmo uma página vazia pode confirmar um novo
checkpoint e incrementar a revisão.

### 25.9. Motor de múltiplas páginas

O motor obtém o bloqueio da sessão autenticada
e lê o checkpoint persistido.

A sincronização inicial deve ter sido concluída.

Para cada página:

1. Validar o checkpoint e a expiração do token.
2. Recuperar os eventos incrementais.
3. Validar o cursor de continuação.
4. Identificar e reconciliar as conversas afetadas.
5. Revalidar a associação à conta local e o token.
6. Persistir os dados e o checkpoint atomicamente.
7. Continuar quando has_more for verdadeiro.

Cada página é confirmada independentemente.

O limite predefinido é de 1000 páginas por execução.

Um limite inválido produz ValueError.

Quando o limite é atingido antes de terminar o feed,
o motor lança SyncPageLimitError.

As páginas anteriormente confirmadas permanecem
persistidas e podem ser utilizadas para retomar.

### 25.10. Cursores e prevenção de ciclos

Uma página não vazia não pode devolver
exatamente o cursor utilizado no pedido.

O motor de múltiplas páginas deteta repetições
exatas de cursores já encontrados na execução.

Uma página terminal vazia pode repetir
o cursor utilizado no pedido.

A deteção de ciclos é limitada à igualdade
dos valores opacos dos cursores.

Não demonstra progressão semântica do feed.

O limite de páginas protege contra execuções
indefinidas do ciclo incremental.

### 25.11. Concorrência e isolamento

As operações que partilham a mesma instância
de AuthClient são serializadas pelo bloqueio
da sessão autenticada.

O bloqueio permanece adquirido durante
a operação incremental de múltiplas páginas.

O controlo de revisões do SQLite protege
contra conflitos entre motores independentes.

Os dados são isolados por servidor e utilizador,
mesmo quando as contas partilham o ficheiro SQLite
e possuem identificadores de conversas coincidentes.

### 25.12. Sessão e expiração de tokens

A sincronização exige uma sessão válida,
um transporte REST correspondente e uma conta local.

As operações que aguardam o bloqueio não podem
mudar inadvertidamente para uma sessão substituída.

O logout aguarda pela libertação do bloqueio.

O token é validado antes do pedido incremental
e novamente antes da persistência.

A expiração do token entre páginas preserva
os checkpoints anteriormente confirmados.

A associação à conta local é validada na entrada
do motor e antes da persistência de cada página.

A renovação automática dos tokens permanece
reservada para o ponto 64.

### 25.13. Falhas, cancelamento e recuperação

Uma falha na recolha ou validação de uma página
impede a persistência dessa página.

Um conflito de checkpoint impede a atualização
com dados desatualizados.

O cancelamento antes do COMMIT preserva
o estado anteriormente confirmado.

O cancelamento depois do COMMIT pode deixar
os novos dados corretamente persistidos.

A aplicação deve consultar o checkpoint local
quando o resultado transacional for incerto.

As páginas confirmadas antes de uma falha
não são revertidas.

A recuperação pode ser executada por uma nova
instância de SyncEngine, utilizando a mesma
conta local e o checkpoint persistido.

### 25.14. Entrega, leitura e eliminação de mensagens

A reconciliação recupera os estados atualmente
autorizados pelo servidor.

O remetente pode consultar os estados autorizados
dos destinatários.

Cada destinatário recebe os estados que lhe
são disponibilizados pela API.

A eliminação lógica preserva o identificador
da mensagem e o timestamp deleted_at,
removendo o conteúdo do snapshot.

A substituição atómica evita a duplicação
de mensagens e estados durante a recuperação.

### 25.15. Permissões e participantes

Os eventos de alteração de participantes
determinam quais as conversas a reconciliar.

Quando uma conversa deixa de estar acessível,
o cliente remove a respetiva cache local.

A readmissão provoca uma nova recolha do snapshot
atualmente autorizado pela API.

O cliente não assume continuidade de autorização
entre períodos distintos de participação.

A visibilidade do histórico após readmissão
é determinada pelas regras do servidor.

A remoção da cache depende da execução
da sincronização e não é instantânea.

A gestão automática de permissões e da interface
continua a ser responsabilidade dos pontos seguintes.

### 25.16. Persistência entre sessões

Os checkpoints e a cache SQLite sobrevivem
ao logout e à criação de novas sessões.

Um novo login do mesmo utilizador no mesmo servidor
recupera a identidade da conta local existente.

Uma nova instância REST e um novo SyncEngine
podem recuperar os eventos pendentes.

O logout não elimina automaticamente a cache.

Os tokens permanecem em memória e não são
persistidos pelo motor incremental.

### 25.17. Exemplo de utilização

Com uma sessão autenticada e uma conta local:

    engine = SyncEngine(rest, auth)

Para executar a sincronização inicial:

    checkpoint = await engine.full_sync()

Para recuperar alterações posteriores:

    checkpoint = await engine.incremental_sync()

Para processar uma única página:

    result = await engine.incremental_sync_page()

    checkpoint = result.checkpoint

    has_more = result.has_more

A aplicação cliente deverá gerir o ciclo de vida
do transporte REST e da sessão autenticada.

A execução do motor não determina, por si só,
a transição do cliente para ONLINE.

### 25.18. Testes automatizados

Distribuição dos 306 novos testes do ponto 61:

| Categoria | Testes |
|---|---:|
| Modelos e validação de eventos | 110 |
| Obtenção de páginas de alterações | 34 |
| Identificação das conversas afetadas | 15 |
| Reconciliação das conversas | 72 |
| Persistência incremental atómica | 14 |
| Motor de múltiplas páginas | 18 |
| Concorrência | 6 |
| Segurança da sessão | 10 |
| Cancelamento e recuperação | 7 |
| Segurança e isolamento | 6 |
| Integração real de conversas e mensagens | 4 |
| Integração real de estados e eliminação | 4 |
| Integração real de participantes | 3 |
| Integração real de paginação e recuperação | 3 |
| Total | 306 |

Os testes unitários utilizam comunicação HTTP simulada.

Os testes de persistência utilizam SQLite real.

Os 14 testes de integração utilizam a API real
num servidor temporário na porta 8001.

### 25.19. Resultados da validação

Validação realizada em 2026-12-10:

| Validação | Resultado |
|---|---|
| Novos testes unitários incrementais | 292 aprovados |
| Tempo da regressão unitária incremental | 30.54 segundos |
| Novos testes de integração real | 14 aprovados |
| Tempo da integração incremental | 112.19 segundos |
| Total de novos testes incrementais | 306 aprovados |
| Regressão integral do cliente | 820 aprovados |
| Tempo da regressão do cliente | 241.88 segundos |
| Testes do servidor recolhidos | 490 |
| Total global recolhido | 1310 |
| Tempo da recolha global | 4.76 segundos |
| Erros de recolha | 0 |
| Integridade SQLite | OK |
| Compilação Python | OK |
| Dependências | OK |
| Imports diretos do servidor ou GUI | Nenhum |
| Alembic head do servidor | c62a4f901bde |
| Produção v0.0.4.1 | Ativa e saudável |

A regressão integral do cliente foi executada
através do ambiente isolado de testes.

A execução conjunta dos 1310 testes permanece
pendente até ao ponto 68.

### 25.20. Segurança e limitações

A cache SQLite não é encriptada.

A exclusão de campos sensíveis das representações
repr não impede a exposição através de serialização,
inspeção de memória ou logging HTTP.

A eliminação lógica de dados não garante
a eliminação física dos vestígios em disco.

A recolha REST de snapshots não constitui
uma única transação no servidor.

Alterações concorrentes de permissões podem exigir
reconciliações posteriores.

Os snapshots são recolhidos sequencialmente
e mantidos em memória antes da persistência.

Uma conversa pode ser recolhida várias vezes
quando é afetada por eventos em páginas diferentes.

Ainda não existem limites globais de memória
ou duração para a operação de sincronização.

Não existe uma auditoria completa de segurança
ou validação de desempenho em larga escala.

### 25.21. Próximos passos

- Ponto 62: transporte WebSocket e heartbeat.
- Ponto 63: reconexão automática e backoff.
- Ponto 64: renovação automática JWT.
- Ponto 65: recuperação de cursores inválidos ou expirados.
- Ponto 66: reconciliação automática de permissões.
- Ponto 67: testes de desconexão e recuperação.
- Ponto 68: regressão integral global.
- Ponto 69: documentação final da Fase 6.3.

O motor incremental está implementado e validado.

A integração automática dos mecanismos de comunicação,
autenticação e sincronização permanece em desenvolvimento.

## Ponto 62.1 e 62.2 - Contrato e arquitetura WebSocket do cliente

### Estado

- Ponto 62.1: analise do contrato concluida.
- Ponto 62.2: arquitetura definida e validada.
- Implementacao WebSocket: pendente.
- Baseline: 6181b0d16a507a6f1a53859439ecc049d5990c4e.
- Cliente: 820 testes anteriormente aprovados.
- Servidor: 490 testes anteriormente aprovados.

### Contrato confirmado

- Endpoint: /api/v1/ws.
- Autenticacao: Authorization Bearer access token.
- Transporte: mensagens JSON de texto UTF-8.
- Limite de mensagens enviadas pelo cliente: 4096 bytes.
- Eventos do servidor:
  - connection.established
  - message.created
  - message.delivered
  - message.read
  - message.deleted
  - ping
  - pong
  - error
- Eventos aceites do cliente: ping e pong.
- Envelope do servidor: type, event_id, timestamp e data.
- event_id nao representa uma sequencia incremental.
- O cliente deve confirmar a identidade autenticada.
- O heartbeat de aplicacao exige a devolucao do ping_id.
- Heartbeat do servidor: intervalo default de 30 segundos.
- Timeout default do heartbeat: 10 segundos.
- Os valores do heartbeat do servidor sao configuraveis.
- A renovacao JWT exige uma nova ligacao WebSocket.

### Encerramento e autenticacao

- 1000: encerramento normal.
- 1001: encerramento do servidor ou cancelamento.
- 1003: formato binario nao suportado.
- 1008: autenticacao inicial rejeitada.
- 1009: mensagem demasiado grande.
- 1011: erro interno ou falha de envio.
- 1013: limite de ligacoes ou gestor encerrado.
- 4401: autenticacao invalida ou expirada.
- 4408: timeout de heartbeat.

Uma rejeicao antes da aceitacao do WebSocket pode
ser apresentada como erro HTTP do handshake.

O cliente nao deve interpretar automaticamente
todas as rejeicoes HTTP como expiracao do JWT.

### Modulos propostos

- Client/websocket_models.py:
  validacao do envelope e dos payloads WebSocket.
- Client/websocket.py:
  transporte assincrono, rececao, envio e heartbeat.
- Client/sync_coordinator.py:
  sinalizacao e coordenacao da sincronizacao.
- Client/engine.py:
  ciclo de vida, autenticacao, estados e reconexao.

O transporte nao deve importar modulos internos
do servidor nem depender de PySide6.

### Reutilizacao de componentes

- ClientConfig.websocket_url para construir o endpoint.
- AuthClient para identificar a sessao autenticada.
- RestClient para operacoes REST.
- SyncEngine para sincronizacao persistente.
- LocalStorage para dados e cursores.
- ClientState para estados publicos do cliente.
- parse_message para eventos de mensagens.
- parse_message_status para eventos de estados.

### Dependencias

Versoes confirmadas no ambiente de desenvolvimento:

- websockets: 17.4
- httpx: 0.29.0
- aiosqlite: 0.22.1
- PyJWT: 2.15.1

Utilizar websockets.asyncio.client.connect e
additional_headers para o cabecalho Authorization.

As dependencias efetivas do cliente devem ser
declaradas em Client/requirements.txt durante
a implementacao.

### Configuracao inicial proposta

- Timeout de ligacao: 10 segundos.
- Timeout de confirmacao da ligacao: 10 segundos.
- Timeout de encerramento: 5 segundos.
- Limite de rececao: 1048576 bytes.
- Limite de envio: 4096 bytes.
- Ping nativo: intervalo de 20 segundos.
- Timeout de pong nativo: 20 segundos.
- Reconexao inicial: 1 segundo.
- Reconexao maxima: 30 segundos.
- Backoff exponencial com jitter.
- Sincronizacao periodica: 30 segundos.

O heartbeat JSON de aplicacao e independente
do mecanismo nativo Ping/Pong do protocolo.

### Concorrencia e consistencia

- Uma unica tarefa de rececao WebSocket.
- Heartbeat independente das operacoes REST e SQLite.
- Uma sincronizacao ativa por conta e armazenamento.
- Agrupamento de notificacoes sem perda de sinalizacao.
- Eventos recebidos durante a sincronizacao devem
  poder desencadear uma nova leitura.
- Eventos anteriores a connection.established nao
  devem ser aplicados diretamente a cache.
- Confirmar a identidade antes da recuperacao REST.
- Isolar notificacoes pertencentes a sessoes anteriores.
- Serializar a renovacao de tokens.
- Cancelar tarefas e reconexoes no encerramento voluntario.
- Preservar o ultimo cursor confirmado.
- Nunca derivar cursores a partir de eventos WebSocket.
- Nunca alterar diretamente a cache com notificacoes.
- REST permanece a fonte de verdade.
- Evitar que credenciais atravessem redirecionamentos
  para origens nao autorizadas.
- Nao incluir tokens, cursores ou mensagens nos logs.

### Integracao futura com VCCChat Desktop

O cliente Python deve fornecer interfaces assincronas
e estados observaveis independentes da interface grafica.

A futura aplicacao PySide6 para Windows e Linux deve
consumir os componentes publicos do cliente.

O transporte WebSocket nao deve conhecer widgets,
janelas, sinais Qt ou outros componentes graficos.

### Limites desta etapa

- Nenhum modulo Python criado ou alterado.
- Nenhuma dependencia instalada.
- Nenhuma migracao.
- Nenhuma alteracao as bases de dados.
- Nenhuma alteracao ao servidor de producao.
- Nenhum teste de integracao executado.
- Nenhum commit ou push.

## Ponto 62.3 - Modelos de eventos WebSocket

### Estado

- Modelos WebSocket implementados.
- Testes unitarios especificos aprovados.
- Transporte WebSocket ainda pendente.

### Ficheiros

- Client/websocket_models.py
- tests/client/test_websocket_models.py

### Interface publica

- WebSocketEventType
- WebSocketEvent
- WebSocketProtocolError
- parse_server_event
- encode_ping
- encode_pong

### Validacao

- Envelope JSON com type, event_id, timestamp e data.
- Identificadores de eventos UUID v4.
- Timestamps de eventos UTC.
- Validacao dos oito tipos conhecidos.
- Reutilizacao dos modelos REST de mensagens e estados.
- Rejeicao de JSON invalido e atributos duplicados.
- Rejeicao de valores numericos nao finitos.
- Rejeicao de mensagens binarias.
- Limite de rececao de 1048576 bytes.
- Limite de envio de 4096 bytes UTF-8.
- Preservacao exata do ping_id recebido.
- Payload excluido da representacao de diagnostico.

### Compatibilidade

Eventos desconhecidos com envelope valido sao
aceites como notificacoes genericas.

Esses eventos sinalizam a necessidade de
sincronizacao, sem modificar diretamente a cache.

Os modelos nao avancam cursores incrementais.

Os modelos nao dependem diretamente do servidor,
do transporte WebSocket, do SQLite ou da GUI.

A validacao da identidade da ligacao, a rececao
assincrona e a gestao do heartbeat serao
implementadas nos pontos seguintes.

### Validacao de testes

Os testes desta etapa sao unitarios e nao
necessitam de um servidor em execucao.

A regressao integral e os testes de integracao
serao realizados nas etapas seguintes.

## Ponto 62.4 - Transporte WebSocket assincrono

### Estado

- Ponto 62.3: concluido com 162 testes aprovados.
- Transporte WebSocket implementado.
- Testes unitarios de modelos e transporte aprovados.
- Autenticacao aplicacional e heartbeat JSON pendentes.

### Ficheiros

- Client/websocket.py
- tests/client/test_websocket_transport.py
- Client/requirements.txt

### Interface publica

- WebSocketTransport
- WebSocketTransportError
- WebSocketTransportStateError
- WebSocketTimeoutError
- WebSocketHandshakeError
- WebSocketClosedError

Operacoes assincronas:

- open(access_token=...)
- receive_text()
- send_text(raw)
- aclose()

A propriedade is_open representa exclusivamente
o estado do transporte WebSocket.

Nao representa o estado ONLINE do cliente.

### Seguranca

- Authorization Bearer no handshake HTTP.
- Validacao do token antes de construir o cabecalho.
- Redirecionamentos HTTP bloqueados.
- Proxies automaticos desativados.
- Validacao TLS por defeito.
- Logs internos do transporte suprimidos.
- Rejeicao de mensagens binarias.
- Limites de tamanho em bytes UTF-8.
- Excecoes sem payloads nem credenciais.

### Concorrencia

- Abertura e encerramento serializados.
- Envio serializado.
- Uma unica rececao em simultaneo.
- Cancelamento da rececao liberta o estado.
- Encerramento idempotente.
- Sem acesso direto ao SQLite.

### Dependencias

As dependencias efetivas do cliente sao declaradas
em Client/requirements.txt, a partir dos imports
dos modulos do cliente e das versoes instaladas.

### Limites desta etapa

- Sem validacao de connection.established.
- Sem confirmacao da identidade do utilizador.
- Sem heartbeat JSON de aplicacao.
- Sem renovacao de tokens.
- Sem reconexao automatica.
- Sem sincronizacao automatica.
- Sem testes de integracao com o servidor.
- Sem alteracoes ao servidor de producao.

As funcionalidades pendentes serao implementadas
nos pontos seguintes.

## Ponto 62.5 - Autenticacao WebSocket

### Estado

- Ponto 62.4 concluido.
- Transporte: 76 novos testes aprovados.
- Regressao de modelos e transporte: 238 testes.
- Confirmacao da identidade WebSocket implementada.
- Testes unitarios de autenticacao aprovados.

### Interface publica

- WebSocketClient
- WebSocketAuthenticationError
- WebSocketConfirmationTimeoutError

Operacoes assincronas:

- connect(access_token=..., expected_user_id=...)
- aclose()

Propriedades:

- config
- is_connected
- connection_id
- user_id
- pending_sync

Operacao de sinalizacao:

- take_pending_sync()

### Confirmacao da ligacao

O handshake do transporte nao constitui confirmacao
da identidade ao nivel da aplicacao.

O cliente aguarda connection.established e valida
o user_id em relacao a identidade autenticada.

A confirmacao utiliza o connect_timeout configurado,
como prazo separado do handshake HTTP.

Uma identidade inesperada encerra a ligacao.

A propriedade is_connected representa uma ligacao
WebSocket cuja identidade foi confirmada.

Nao representa o estado ONLINE do motor do cliente.

### Eventos anteriores a confirmacao

Notificacoes validas recebidas antes da confirmacao
sao agrupadas num indicador de sincronizacao pendente.

O cliente nao conserva uma fila ilimitada de payloads.

O indicador so fica disponivel depois da confirmacao
da identidade.

O heartbeat ping recebido durante a confirmacao
obtem uma resposta pong com o ping_id original.

Eventos pong sao ignorados nesta fase.

Erros de protocolo impedem a confirmacao.

### Encerramento

- Limpeza da identidade e sinalizacao pendente.
- Encerramento idempotente.
- Protecao contra ligacoes duplicadas.
- Serializacao de abertura e encerramento.
- Limpeza apos falha ou cancelamento da confirmacao.
- Preservacao do erro principal quando a limpeza falha.
- Repeticao explicita do encerramento se necessario.

### Limites desta etapa

- Sem renovacao automatica de tokens.
- Sem rececao continua apos a confirmacao.
- Sem distribuicao automatica de notificacoes.
- Sem reconexao automatica.
- Sem acesso ao SQLite.
- Sem alteracao de cursores incrementais.
- Sem dependencias adicionais.
- Sem alteracoes ao servidor.

A confirmacao da ligacao utiliza um transporte simulado
nos testes unitarios.

A validacao com o servidor real sera efetuada em
ambiente isolado na porta 8001.

## Ponto 62.6 - Rececao de eventos WebSocket

### Estado

- Ponto 62.5 concluido.
- Autenticacao: 61 novos testes aprovados.
- Regressao anterior: 299 testes aprovados.
- Rececao continua implementada.
- Distribuicao de eventos implementada.
- Novos testes unitarios e regressao WebSocket aprovados.

### Interface publica

WebSocketClient disponibiliza:

- run_receiver()
- wait_for_sync()
- receiver_running
- pending_sync
- take_pending_sync()

O chamador deve executar run_receiver numa tarefa
asyncio dedicada e supervisionar o seu resultado.

Apenas uma tarefa de rececao pode estar ativa.

### Distribuicao

- message.created: sinalizar sincronizacao.
- message.deleted: sinalizar sincronizacao.
- message.delivered: sinalizar sincronizacao.
- message.read: sinalizar sincronizacao.
- Eventos desconhecidos: sinalizar sincronizacao.
- ping: devolver imediatamente o ping_id em pong.
- pong: nao desencadear sincronizacao.
- error: propagar erro de protocolo.
- connection.established repetido: erro de protocolo.

### Sinalizacao

O indicador booleano e um asyncio.Event permitem
agrupar notificacoes sem criar filas de payloads.

wait_for_sync aguarda uma notificacao sem a consumir.

take_pending_sync consome a sinalizacao existente.

O futuro coordenador deve consumir a sinalizacao
antes de iniciar a sincronizacao.

Notificacoes posteriores voltam a ativar o indicador.

### Concorrencia e isolamento

- Rececao independente de operacoes REST e SQLite.
- Uma unica tarefa de rececao.
- Resposta ao heartbeat sem aguardar sincronizacao.
- Cedencia cooperativa do event loop entre eventos.
- Sinalizacao independente por ligacao autenticada.
- Esperas antigas nao podem observar uma nova sessao.
- Encerramento cancela e aguarda a tarefa de rececao.
- Falhas de rececao invalidam a identidade.
- Esperas pendentes sao desbloqueadas no encerramento.
- Excecoes de rececao propagadas ao supervisor.

O supervisor deve encerrar explicitamente o cliente
apos uma falha de rececao e antes de reconectar.

### Consistencia

Os eventos WebSocket nao modificam a cache local.

Os eventos WebSocket nao avancam cursores.

Nao existe uma fila ilimitada de notificacoes.

REST permanece a fonte de verdade.

### Limites desta etapa

- Sem renovacao automatica de tokens.
- Sem reconexao automatica.
- Sem coordenador de sincronizacao.
- Sem medicao de latencia do heartbeat.
- Sem timeout adicional de heartbeat aplicacional.
- Sem testes de integracao com o servidor real.
- Sem alteracoes ao servidor ou bases de dados.

A resposta ping/pong ja funciona durante a rececao.

A deteccao adicional de falhas de heartbeat e a
supervisao serao implementadas nos pontos seguintes.


## Ponto 62.7 - Heartbeat e deteccao de falhas

### Estado

Concluido e validado com testes unitarios e regressao
completa dos componentes WebSocket do cliente.

### Objetivos

- Deteccao de ausencia de heartbeat JSON do servidor.
- Deteccao de bloqueio durante o envio de pong.
- Separacao entre falhas de transporte e de aplicacao.
- Preservacao da rececao assincrona e isolamento de sessoes.

### Ficheiros

- Client/websocket.py
- tests/client/test_client_websocket_heartbeat.py
- docs/CLIENT-SYNC-v0.0.5.md

### Interface publica

- WebSocketClient(config, *, heartbeat_timeout=45.0,
  pong_send_timeout=10.0)
- WebSocketHeartbeatTimeoutError
- APPLICATION_HEARTBEAT_TIMEOUT
- APPLICATION_PONG_SEND_TIMEOUT

WebSocketHeartbeatTimeoutError deriva de WebSocketTimeoutError.

A propriedade phase identifica a operacao que falhou:

- receive_ping: ausencia de ping dentro do prazo.
- send_pong: timeout durante o envio da resposta pong.

### Configuracao

| Parametro | Valor por defeito |
|---|---:|
| Intervalo ping nativo | 20 segundos |
| Timeout pong nativo | 20 segundos |
| Intervalo ping JSON do servidor | 30 segundos |
| Timeout pong JSON do servidor | 10 segundos |
| Timeout local de rececao ping | 45 segundos |
| Timeout local de envio pong | 10 segundos |

Os valores locais sao configuraveis no construtor
do WebSocketClient.

Os timeouts devem ser numericos, finitos e positivos.
Valores booleanos nao sao aceites.

O servidor permite configurar o heartbeat atraves de:

- VCCCHAT_HEARTBEAT_INTERVAL
- VCCCHAT_HEARTBEAT_TIMEOUT

Nao existe negociacao automatica destes valores.

O timeout de rececao do cliente deve ser ajustado
quando o intervalo do servidor for alterado.

### Funcionamento

- O prazo inicial e criado depois da confirmacao
  da identidade autenticada.
- O relogio monotónico do event loop e utilizado
  para calcular os prazos.
- Apenas um ping JSON valido renova o prazo.
- A resposta pong preserva exatamente o ping_id.
- O envio de pong possui um prazo local limitado.
- Notificacoes de mensagens nao renovam o prazo.
- Eventos pong nao renovam o prazo.
- Mensagens acumuladas nao impedem a deteccao
  de um prazo expirado.
- Um ping tardio nao recupera uma sessao expirada.

### Concorrencia

- Uma unica tarefa de rececao WebSocket.
- Sem tarefas adicionais de monitorizacao.
- Sem polling dedicado de heartbeat.
- Sem acesso direto ao SQLite.
- Sem dependencia da interface grafica.
- Sem dependencia dos modulos internos do servidor.
- Sem bloqueio pelas operacoes REST assincronas,
  desde que o event loop permaneça responsivo.

### Deteccao de falhas

O timeout local de heartbeat gera
WebSocketHeartbeatTimeoutError.

Os erros de transporte e protocolo continuam
a ser propagados sem alteracao da sua classificacao.

Os codigos de encerramento enviados pelo servidor
sao preservados, incluindo:

- 4401: autenticacao invalida ou expirada.
- 4408: timeout de heartbeat.

Uma ligacao encerrada sem codigo recebido continua
a ser representada localmente pelo codigo 1006.

O timeout local nao inventa um codigo 4408
recebido do servidor.

### Limpeza e isolamento

Quando o recetor termina:

- A identidade autenticada e invalidada.
- O prazo de heartbeat e eliminado.
- A sinalizacao pendente e descartada.
- As esperas da sessao anterior sao desbloqueadas.
- Uma nova sessao obtem um novo prazo.

O controlador deve executar aclose() antes
de estabelecer uma nova ligacao.

O encerramento fisico do transporte continua
sob responsabilidade do controlador.

### Consistencia dos dados

- REST permanece a fonte de verdade.
- Eventos WebSocket sao notificacoes.
- O heartbeat nao modifica dados locais.
- O heartbeat nao modifica cursores.
- O heartbeat nao inicia sincronizacao diretamente.

### Testes validados

| Grupo | Testes aprovados |
|---|---:|
| Servidor - etapas anteriores | 490 |
| Cliente anterior ao WebSocket | 820 |
| Modelos WebSocket | 162 |
| Transporte WebSocket | 76 |
| Autenticacao WebSocket | 61 |
| Rececao de eventos WebSocket | 50 |
| Heartbeat | 39 |
| Total WebSocket | 388 |
| Total cliente | 1208 |
| Total acumulado do projeto | 1698 |

Os totais representam testes aprovados nas etapas
de desenvolvimento e nao uma regressao integral
executada nesta etapa.

### Limites desta etapa

- Sem reconexao automatica.
- Sem backoff automatico.
- Sem renovacao automatica de tokens JWT.
- Sem coordenador de sincronizacao.
- Sem supervisao automatica do transporte.
- Sem testes de integracao do novo heartbeat
  com o servidor real.
- Sem alteracoes ao servidor de producao.
- Sem novas dependencias.
- Sem commit ou push.

### Proximo passo

Ponto 62.8 - Reconexao automatica.


## Ponto 62.8 - Reconexao automatica

### Estado

Concluido ao nivel dos testes unitarios e da regressao
dos componentes WebSocket do cliente.

### Objetivos

- Reconexao automatica apos falhas recuperaveis.
- Classificacao de falhas de transporte e autenticacao.
- Backoff exponencial com equal jitter.
- Encerramento seguro do transporte anterior.
- Isolamento entre sessoes autenticadas.
- Cancelamento das tentativas de reconexao.
- Preservacao dos componentes anteriormente validados.

### Ficheiros

- Client/websocket_supervisor.py
- tests/client/test_client_websocket_supervisor.py
- docs/CLIENT-SYNC-v0.0.5.md

Os modulos de transporte, modelos, autenticacao,
configuracao, armazenamento e sincronizacao
permanecem inalterados.

### Interface publica

- ReconnectDecision
- classify_reconnect_error()
- ReconnectBackoff
- SupervisorCredentials
- SupervisorState
- SupervisorCleanupError
- WebSocketSupervisor

### Politica de reconexao

As falhas sao classificadas como:

- RETRY: falha recuperavel.
- AUTH_REQUIRED: autenticacao necessita de intervencao.
- FATAL: falha nao recuperavel automaticamente.
- STOP: cancelamento ou encerramento voluntario.

Codigos WebSocket recuperaveis:

- 1000
- 1001
- 1006
- 1011
- 1012
- 1013
- 4408

O codigo recebido 4401 determina AUTH_REQUIRED.

Codigos locais de rejeicao de protocolo ou politica
prevalecem sobre um encerramento remoto normal ou
sobre a ausencia de um codigo recebido.

Os erros HTTP 429, 502, 503 e 504 sao recuperaveis.

Os erros HTTP 401 e 403 determinam AUTH_REQUIRED,
sem assumir automaticamente que o JWT expirou.

Erros de identidade, protocolo, estado invalido
e excecoes desconhecidas sao tratados como fatais.

Os timeouts WebSocket e a excecao generica de transporte
sao recuperaveis segundo a politica atual.

### Backoff exponencial

A configuracao existente em ClientConfig e reutilizada:

- reconnect_initial_delay: 1 segundo.
- reconnect_max_delay: 30 segundos.

O limite de atraso cresce exponencialmente:

    1, 2, 4, 8, 16, 30, 30, ...

Equal jitter escolhe um intervalo entre 50 por cento
e 100 por cento do limite calculado.

A primeira tentativa de ligacao e imediata.

Os atrasos seguintes sao aplicados apenas apos falhas
classificadas como recuperaveis.

O algoritmo evita overflow do crescimento exponencial
e mantem o atraso limitado ao maximo configurado.

### Supervisor WebSocket

O WebSocketSupervisor gere uma ligacao de cada vez.

A coroutine run() deve ser executada numa tarefa asyncio
pertencente ao controlador do cliente.

Interface principal:

- run()
- stop()
- state
- running
- is_connected
- connection_generation
- retry_attempts
- last_decision
- cleanup_required
- confirm_recovery(generation)

### Estados do supervisor

- IDLE
- CONNECTING
- CONNECTED
- CLOSING
- BACKOFF
- AUTH_REQUIRED
- FAILED
- STOPPED

Estes estados representam exclusivamente o ciclo de vida
da ligacao WebSocket.

CONNECTED nao equivale ao estado global ONLINE.

### Credenciais e sessoes

SupervisorCredentials contem:

- session_key
- user_id
- access_token

O identificador da sessao e o access token sao excluidos
da representacao de diagnostico do objeto.

O fornecedor de credenciais deve devolver a sessao
autenticada original enquanto esta permanecer valida.

Deve devolver None quando a sessao estiver expirada,
terminada ou invalidada.

O supervisor valida as credenciais antes de cada ligacao,
apos a confirmacao e antes de repetir uma tentativa.

Alteracoes do identificador da sessao, utilizador ou token
impedem a continuacao da mesma execucao do supervisor.

O supervisor nao renova tokens JWT automaticamente.

### Geracoes da ligacao

Cada nova ligacao autenticada recebe uma nova geracao.

As geracoes nao sao reutilizadas durante a vida
da mesma instancia do supervisor.

Uma confirmacao de recuperacao deve corresponder
a geracao atualmente ligada.

Confirmacoes antigas nao podem reiniciar o backoff
de uma nova ligacao.

### Confirmacao de recuperacao

O handshake WebSocket nao reinicia automaticamente
o backoff durante o ciclo de reconexao.

O coordenador deve chamar:

    confirm_recovery(connection_generation)

apenas depois de concluir a recuperacao e sincronizacao
da ligacao correspondente.

A operacao e idempotente para a mesma geracao.

A integracao efetiva com o motor de sincronizacao
sera desenvolvida nos pontos seguintes.

### Encerramento e cancelamento

- Uma unica execucao ativa do supervisor.
- Uma unica ligacao supervisionada.
- Um unico recetor WebSocket.
- Cancelamento de tentativas durante o handshake.
- Cancelamento de esperas durante backoff.
- Encerramento do transporte anterior antes de reconectar.
- Protecao do encerramento contra cancelamentos repetidos.
- Falhas de encerramento impedem uma nova ligacao.
- stop() permite repetir a limpeza de um transporte
  cujo encerramento tenha falhado.

O controlador deve coordenar a tarefa de run() desde
a sua criacao ate ao encerramento.

O caso de stop() antes de run() comecar a executar
devera ser validado na etapa de ciclo de vida.

O controlador deve parar o supervisor durante logout
ou substituicao da sessao autenticada.

### Consistencia dos dados

- REST permanece a fonte de verdade.
- WebSocket continua a funcionar como notificacao.
- O supervisor nao escreve na base de dados.
- O supervisor nao modifica cursores.
- O supervisor nao obtem novos checkpoints.
- O supervisor nao inicia sincronizacao diretamente.
- A ligacao recuperada nao determina por si so ONLINE.

### Testes validados

| Grupo | Testes aprovados |
|---|---:|
| Servidor - etapas anteriores | 490 |
| Cliente anterior ao WebSocket | 820 |
| Modelos WebSocket | 162 |
| Transporte WebSocket | 76 |
| Autenticacao WebSocket | 61 |
| Rececao de eventos WebSocket | 50 |
| Heartbeat | 39 |
| Politica de reconexao e backoff | 84 |
| Supervisor assincrono | 52 |
| Total WebSocket | 524 |
| Total cliente | 1344 |
| Total acumulado do projeto | 1834 |

Os testes do supervisor utilizam um cliente WebSocket
simulado e esperas assincronas controladas.

Os totais representam testes aprovados nas etapas
de desenvolvimento e nao uma regressao integral
executada nesta etapa.

### Limites desta etapa

- Sem integracao com o coordenador de sincronizacao.
- Sem recuperacao automatica do cursor incremental.
- Sem renovacao automatica de JWT.
- Sem transicoes automaticas do estado global ONLINE.
- Sem monitorizacao continua da sessao durante uma
  ligacao ativa pelo fornecedor de credenciais.
- Sem integracao completa com o ciclo de vida do cliente.
- Sem validacao integrada do supervisor com servidor real.
- Sem classificacao especifica de todos os erros TLS.
- Sem alteracoes ao servidor de producao.
- Sem novas dependencias.
- Sem commit ou push.

### Proximo passo

Ponto 62.9 - Integracao com sincronizacao incremental.

Os pontos seguintes devem integrar o supervisor com
o motor de sincronizacao, recuperar alteracoes perdidas
e coordenar o ciclo de vida global do cliente.


## Ponto 62.9 - Integracao com sincronizacao incremental

### Estado

Concluido ao nivel dos testes unitarios e da integracao
interna entre o supervisor WebSocket, o coordenador,
o motor de sincronizacao REST e o armazenamento SQLite.

A integracao ponta a ponta com o servidor real
permanece pendente.

### Objetivos

- Integrar notificacoes WebSocket com sincronizacao REST.
- Agrupar notificacoes sucessivas.
- Evitar perda de notificacoes durante sincronizacao.
- Executar sincronizacao periodica.
- Serializar operacoes de sincronizacao.
- Preservar cursores persistidos.
- Isolar sessoes e geracoes de ligacao.
- Confirmar recuperacao depois da sincronizacao.

### Ficheiros

Ficheiros criados:

- Client/sync_coordinator.py
- tests/client/test_sync_coordinator.py
- tests/client/test_sync_coordinator_integration.py

Ficheiros ampliados:

- Client/websocket_supervisor.py
- tests/client/test_client_websocket_supervisor.py

Documentacao:

- docs/CLIENT-SYNC-v0.0.5.md

Os modulos de autenticacao, REST, armazenamento,
modelos e sincronizacao incremental permanecem
inalterados.

### Arquitetura

    WebSocketSupervisor
            |
            v
    SynchronizationCoordinator
            |
            v
        SyncEngine
          /    |
         /     |
        REST  SQLite

O WebSocket sinaliza a existencia de alteracoes.

REST permanece a fonte de verdade.

O SyncEngine continua responsavel pela reconciliacao
dos dados e persistencia atomica dos cursores.

O coordenador nao escreve diretamente em SQLite.

### Interface do supervisor

Operacoes acrescentadas:

- is_current_generation(generation)
- wait_for_connection(after_generation=0)
- pending_sync(generation)
- take_pending_sync(generation)
- wait_for_sync(generation)
- matches_credentials(generation, credentials)

As operacoes de notificacao sao associadas
a uma geracao de ligacao especifica.

Um consumidor de uma geracao anterior nao pode
consumir notificacoes de uma nova ligacao.

A espera de notificacoes nao consome o sinal pendente.

A espera por ligacao nao cria tarefas adicionais
de rececao ou polling.

### Coordenador de sincronizacao

Classe publica:

    SynchronizationCoordinator

Construtor:

    SynchronizationCoordinator(
        rest,
        auth,
        supervisor,
        session_key=...
    )

Interface:

- run()
- running
- synchronizing

O coordenador utiliza uma instancia do SyncEngine
associada ao RestClient e AuthClient recebidos.

O controlador deve iniciar o supervisor antes
de executar o coordenador.

### Associacao da sessao

O coordenador captura a sessao autenticada original.

A sessao deve:

- Existir.
- Possuir um token nao expirado.
- Possuir uma conta local.
- Corresponder ao servidor REST configurado.

A ligacao WebSocket deve corresponder a:

- Chave da sessao.
- Identificador do utilizador.
- Access token.
- Geracao atualmente ligada.

O supervisor verifica as credenciais sem disponibilizar
os respetivos valores atraves da interface de comparacao.

O controlador deve fornecer uma chave de sessao unica
e partilhada pelo supervisor e coordenador.

A configuracao comum do servidor e a propriedade
do ciclo de vida devem ser garantidas pelo controlador.

### Ciclo de sincronizacao

1. Aguardar uma ligacao WebSocket autenticada.
2. Validar a sessao e geracao.
3. Consumir a notificacao pendente.
4. Executar SyncEngine.incremental_sync().
5. Validar novamente a sessao.
6. Confirmar que a geracao permanece ativa.
7. Verificar se existem novas notificacoes.
8. Repetir a sincronizacao quando necessario.
9. Confirmar recuperacao da geracao.
10. Aguardar notificacao ou intervalo periodico.

Cada nova geracao exige pelo menos uma sincronizacao
incremental bem-sucedida.

### Agrupamento de notificacoes

As notificacoes acumuladas sao representadas
por um indicador booleano.

O indicador e consumido antes da operacao REST.

Notificacoes recebidas durante a sincronizacao
permanecem pendentes e provocam uma leitura adicional.

O coordenador nao cria uma tarefa de sincronizacao
por cada notificacao recebida.

### Sincronizacao periodica

O intervalo utiliza ClientConfig.sync_interval.

Valor por defeito: 30 segundos.

A espera periodica inicia-se depois de concluida
a sincronizacao e processados os sinais pendentes.

Quando o WebSocket estiver desligado, o coordenador
aguarda uma nova geracao autenticada.

A sincronizacao REST independente de uma ligacao
WebSocket ativa nao esta implementada nesta etapa.

### Concorrencia

O coordenador executa uma operacao incremental
de cada vez.

Uma segunda chamada simultanea de run() e rejeitada.

O SyncEngine continua a utilizar a protecao da sessao
autenticada fornecida pelo AuthClient.

O coordenador nao adquire diretamente o bloqueio
nao reentrante de autenticacao.

O controlador futuro deve garantir uma unica
instancia ativa de coordenacao por conta.

### Desconexao durante sincronizacao

Uma operacao REST em curso pode terminar mesmo
quando a ligacao WebSocket for interrompida.

A persistencia continua sujeita as validacoes
de sessao e atomicidade do SyncEngine.

Uma geracao anterior nao pode confirmar a recuperacao
de uma nova ligacao.

Depois da reconexao, o coordenador executa nova
sincronizacao a partir do cursor persistido.

### Confirmacao de recuperacao

O coordenador chama confirm_recovery(generation)
apenas quando:

- A sincronizacao terminou com sucesso.
- A sessao original permanece valida.
- A geracao continua ativa.
- Nao existem notificacoes pendentes nesse momento.

O backoff do supervisor pode entao ser reiniciado.

A confirmacao nao altera diretamente o estado
global do cliente para ONLINE.

### Tratamento de falhas REST

Os erros de sincronizacao sao propagados ao
controlador.

Nao existe repeticao automatica de erros REST
nesta etapa.

Uma falha numa pagina posterior preserva
o ultimo checkpoint confirmado.

Foram validados os codigos HTTP:

- 401
- 403
- 429
- 503

Uma falha nao confirma a recuperacao da ligacao.

A inexistencia de cursor provoca SyncStateError.

A sincronizacao integral automatica e a recuperacao
de cursores invalidos serao tratadas posteriormente.

### Encerramento

O coordenador pode ser cancelado durante:

- Espera de ligacao.
- Espera de notificacao.
- Sincronizacao REST.

O supervisor sinaliza a conclusao do encerramento
apenas depois da limpeza do transporte.

Um pedido de stop nao constitui, por si so,
um estado terminal.

O encerramento normal permite ao coordenador
terminar sem erro.

Uma falha de limpeza continua a ser propagada
e nao e confundida com um encerramento normal.

### Correcoes efetuadas durante o desenvolvimento

1. Condicao de concorrencia no encerramento.

O metodo wait_for_connection podia comunicar
prematuramente uma falha enquanto o supervisor
ainda estava no estado CLOSING.

A espera foi corrigida para aguardar o estado terminal.

Foram acrescentados testes de encerramento normal
e falha de limpeza.

2. Paginacao simulada nos testes de integracao.

Uma pagina intermédia simulada continha um evento
com page_size igual a dois e has_more igual a true.

O validador rejeitou corretamente a pagina.

Os dados de teste foram corrigidos para dois eventos.

O motor de sincronizacao nao foi alterado.

O mecanismo de espera dos testes foi melhorado
para propagar falhas antecipadas do coordenador,
evitando ocultar a excecao original por um timeout.

### Testes validados

| Grupo | Testes aprovados |
|---|---:|
| Servidor - etapas anteriores | 490 |
| Cliente anterior ao WebSocket | 820 |
| Modelos WebSocket | 162 |
| Transporte WebSocket | 76 |
| Autenticacao WebSocket | 61 |
| Rececao de eventos | 50 |
| Heartbeat | 39 |
| Politica de reconexao e backoff | 84 |
| Supervisor assincrono | 52 |
| Interface de notificacoes | 28 |
| Coordenador - testes unitarios | 35 |
| Coordenador - testes de integracao | 11 |
| Total WebSocket e coordenador | 598 |
| Total cliente | 1418 |
| Total acumulado do projeto | 1908 |

Regressao adicional do motor incremental:

- 61 testes aprovados.

Estes 61 testes ja pertencem ao grupo de 820
testes anteriores do cliente e nao sao somados
novamente ao total acumulado.

Os testes de integracao utilizam:

- AuthClient real.
- RestClient real.
- SyncEngine real.
- WebSocketSupervisor real.
- SynchronizationCoordinator real.
- SQLite real em ficheiros temporarios.
- Transporte HTTPX simulado.
- Ligacao WebSocket simulada.

Foram verificadas a integridade SQLite e
a ausencia de violacoes de chaves estrangeiras.

Os totais representam testes aprovados durante
as etapas de desenvolvimento e nao uma regressao
integral executada numa unica operacao.

### Limites desta etapa

- Sem integracao ponta a ponta com o servidor real.
- Sem renovacao automatica JWT.
- Sem repeticao automatica de falhas REST.
- Sem recuperacao automatica de cursores invalidos.
- Sem sincronizacao integral automatica.
- Sem transicoes do estado global ONLINE.
- Sem controlador global do ciclo de vida.
- Sem monitorizacao continua da sessao durante
  todas as esperas de reconexao.
- Sem interface grafica.
- Sem alteracoes ao servidor de producao.
- Sem novas dependencias.
- Sem commit ou push.

### Proximo passo

Ponto 62.10 - Recuperacao apos perda de ligacao.

Consolidar a recuperacao de alteracoes perdidas,
a preservacao do checkpoint e a confirmacao
segura da recuperacao de cada geracao.

Validar os cenarios de falha e reconexao
antes da integracao final do ciclo de vida.


## Ponto 62.10 - Recuperacao apos perda de ligacao

### Estado

Concluido ao nivel da validacao dos mecanismos
de recuperacao implementados nos pontos anteriores.

Nao foram necessarias alteracoes ao codigo do cliente.

Foram acrescentados sete testes de integracao
com SQLite real e transportes simulados.

A integracao ponta a ponta com o servidor real
permanece pendente.

### Objetivos

- Recuperar alteracoes persistidas durante desconexao.
- Recuperar multiplas paginas incrementais.
- Preservar o ultimo checkpoint confirmado.
- Suportar interrupcoes sucessivas durante recuperacao.
- Impedir confirmacao por geracoes obsoletas.
- Preservar atomicidade em caso de falha REST.
- Preservar atomicidade em caso de cancelamento.
- Reiniciar o backoff apenas apos recuperacao.
- Garantir encerramento seguro durante backoff.

### Ficheiros

Ficheiro criado:

- tests/client/test_sync_coordinator_recovery.py

Documentacao atualizada:

- docs/CLIENT-SYNC-v0.0.5.md

Os seguintes componentes permanecem inalterados:

- Client/websocket.py
- Client/websocket_supervisor.py
- Client/sync_coordinator.py
- Client/sync.py
- Client/sync_models.py
- Client/storage.py
- Client/auth.py
- Client/rest.py
- Client/config.py
- Client/state.py

Nenhum ficheiro do servidor foi alterado.

### Recuperacao de alteracoes

O WebSocket constitui um mecanismo de notificacao
com entrega best effort.

O feed incremental REST constitui o mecanismo
de recuperacao de alteracoes persistidas.

A recuperacao nao depende da rececao de todas
as notificacoes WebSocket.

Apos perda de ligacao:

1. Preservar a cache local.
2. Preservar o ultimo checkpoint confirmado.
3. Aguardar reconexao do supervisor.
4. Confirmar a identidade da ligacao.
5. Validar a sessao e a nova geracao.
6. Consultar o feed incremental REST.
7. Aplicar cada pagina atomicamente.
8. Processar notificacoes pendentes.
9. Confirmar recuperacao da geracao atual.

Nao deve ser obtido um novo checkpoint inicial
durante uma reconexao incremental normal.

### Recuperacao sem notificacoes

Foi validado que o coordenador recupera alteracoes
persistidas no servidor mesmo quando nao recebe
nenhuma notificacao WebSocket.

A nova geracao de ligacao obriga a uma operacao
de sincronizacao incremental.

Os pedidos REST utilizam o ultimo cursor
persistido em SQLite.

### Recuperacao de multiplas paginas

O SyncEngine recupera paginas sucessivas enquanto
has_more for verdadeiro.

Cada pagina concluida persiste atomicamente:

- Alteracoes reconciliadas.
- Novo cursor incremental.
- Nova revisao do checkpoint.

A recuperacao da ligacao nao e confirmada
enquanto existirem paginas por processar.

As paginas intermedias devem respeitar o limite
de pagina definido pelo contrato incremental.

### Interrupcoes sucessivas

Uma operacao REST em curso pode terminar
depois da perda da respetiva ligacao WebSocket.

A operacao continua sujeita as validacoes de sessao
e atomicidade do SyncEngine.

O coordenador nao inicia uma segunda sincronizacao
enquanto existir uma operacao em curso.

Depois de terminar a operacao anterior,
o coordenador verifica a geracao atual
e inicia a recuperacao necessaria.

Uma geracao anterior nao pode confirmar a recuperacao
de uma nova geracao.

Foi validado um cenario com quatro geracoes,
incluindo interrupcoes durante uma operacao REST.

### Backoff durante recuperacao

Foram validados atrasos deterministas de:

- 1 segundo.
- 2 segundos.
- 4 segundos.

Os atrasos foram produzidos com uma fonte
de aleatoriedade controlada pelos testes.

O estabelecimento da ligacao nao reinicia
automaticamente o backoff.

A confirmacao da recuperacao da geracao atual
reinicia o contador de tentativas.

### Falhas REST durante recuperacao

Foram validados os seguintes erros HTTP:

- 401 - autenticacao.
- 503 - indisponibilidade temporaria.

Quando uma pagina posterior falha:

- O ultimo checkpoint confirmado permanece valido.
- Os dados das paginas anteriores permanecem persistidos.
- A pagina falhada nao e confirmada.
- O backoff nao e reiniciado.
- A excecao REST e propagada.

A recuperacao automatica de falhas REST e a renovacao
de credenciais nao pertencem a esta implementacao.

### Cancelamento durante recuperacao

Foi validado o cancelamento de uma operacao
de recuperacao depois da persistencia de uma pagina.

A ultima pagina confirmada permanece disponivel.

O cursor nao e avancado por uma pagina
que nao terminou com sucesso.

O cancelamento nao confirma a recuperacao
da ligacao.

A integridade SQLite permanece valida.

### Encerramento durante backoff

O encerramento voluntario do supervisor:

- Cancela a espera de reconexao.
- Impede novas ligacoes.
- Impede novas sincronizacoes.
- Permite terminar o coordenador normalmente.
- Preserva o checkpoint local.
- Nao deixa tarefas assincronas orfas no cenario testado.

### Falha de handshake

Foi validada uma falha HTTP 503 durante
o restabelecimento da ligacao WebSocket.

Um handshake falhado:

- Nao cria uma nova geracao autenticada.
- Nao inicia recuperacao incremental.
- Nao modifica o checkpoint.
- Mantem a progressao do backoff.

A ligacao autenticada seguinte recupera
as alteracoes desde o cursor persistido.

### Testes acrescentados

- test_recovery_missed_notifications_and_multiple_pages
- test_recovery_multiple_disconnects_during_active_sync
- test_recovery_rest_failure_after_committed_page[401]
- test_recovery_rest_failure_after_committed_page[503]
- test_recovery_cancellation_after_committed_page
- test_recovery_stop_during_backoff
- test_recovery_handshake_failure_before_reconnection

Total: sete casos de teste.

Os testes utilizam:

- AuthClient real.
- RestClient real.
- SyncEngine real.
- SynchronizationCoordinator real.
- WebSocketSupervisor real.
- SQLite real em ficheiros temporarios.
- Transporte HTTPX simulado.
- Ligacao WebSocket simulada.
- Backoff com esperas controladas.

Foram verificadas:

- Sequencia dos cursores REST.
- Revisoes dos checkpoints.
- Conteudo da cache local.
- Ausencia de sincronizacoes concorrentes.
- Ausencia de recetores WebSocket concorrentes.
- Integridade SQLite.
- Ausencia de violacoes de chaves estrangeiras.

### Testes validados

| Grupo | Testes aprovados |
|---|---:|
| Servidor - etapas anteriores | 490 |
| Cliente anterior ao WebSocket | 820 |
| Modelos WebSocket | 162 |
| Transporte WebSocket | 76 |
| Autenticacao WebSocket | 61 |
| Rececao de eventos | 50 |
| Heartbeat | 39 |
| Politica de reconexao e backoff | 84 |
| Supervisor assincrono | 52 |
| Interface de notificacoes | 28 |
| Coordenador - testes unitarios | 35 |
| Coordenador - testes de integracao | 11 |
| Recuperacao apos perda de ligacao | 7 |
| Total WebSocket e coordenador | 605 |
| Total cliente | 1425 |
| Total acumulado do projeto | 1915 |

Regressao adicional do motor incremental:

- 61 testes aprovados.

Estes 61 testes ja pertencem ao grupo
de 820 testes anteriores do cliente.

Os totais representam testes aprovados durante
as etapas de desenvolvimento e nao uma regressao
integral executada numa unica operacao.

### Limites desta etapa

- Sem integracao ponta a ponta com o servidor real.
- Sem renovacao automatica de JWT.
- Sem repeticao automatica de falhas REST.
- Sem recuperacao automatica de cursores invalidos.
- Sem sincronizacao integral automatica.
- Sem validacao de reinicio completo do processo.
- Sem transicoes do estado global ONLINE.
- Sem controlador global do ciclo de vida.
- Sem monitorizacao continua de sessao.
- Sem interface grafica.
- Sem novas dependencias.
- Sem alteracoes ao servidor de producao.
- Sem commit ou push.

### Proximo passo

Ponto 62.11 - Gestao do ciclo de vida do cliente.

Integrar os componentes existentes num controlador
responsavel pelo arranque, autenticacao, sincronizacao,
reconexao, estados globais e encerramento.

O controlador deve preservar a independencia
relativamente a qualquer interface grafica.

O futuro cliente desktop e o futuro gateway Web
poderao utilizar o mesmo nucleo Python,
mediante interfaces e gestao de sessoes adequadas.


---

## Ponto 62.11 - Gestao do ciclo de vida do cliente

Estado: concluido ao nivel dos componentes e testes
com transportes simulados e armazenamento SQLite real.

### 62.11.1 - Objetivo

Disponibilizar um controlador principal independente
da interface grafica e do codigo interno do servidor.

O ClientEngine agrega ClientConfig, AuthClient,
RestClient, WebSocketSupervisor e
SynchronizationCoordinator.

O coordenador utiliza SyncEngine e LocalStorage.

### 62.11.2 - Interface publica

Modulo: Client/engine.py

Operacoes assincronas:

    await engine.start()
    await engine.login(username, password)
    await engine.connect(synchronize=True)
    await engine.logout()
    await engine.stop()

Observacao assincrona:

    status = engine.status

    status = await engine.wait_for_status(
        after_revision=status.revision
    )

Propriedades:

- config
- status
- state
- started
- user
- is_authenticated
- is_connected
- is_online

ClientEngineStatus e um snapshot imutavel:

- revision
- state
- started
- stopping
- cleanup_failed

A revisao aumenta quando o estado publicado muda.

A observacao devolve o snapshot mais recente,
nao uma fila historica de todas as transicoes.

O controlador pertence a um unico event loop.

A interface publica nao disponibiliza tokens
ou chaves privadas de sessao.

### 62.11.3 - Arranque

start() inicializa REST e autenticacao.

Nao estabelece automaticamente uma ligacao WebSocket.

A criacao do controlador nao inicia pedidos HTTP.

Chamadas concorrentes de start() sao serializadas.

STOPPED e terminal: a instancia nao pode reiniciar.

### 62.11.4 - Autenticacao e identidade

login() exige um controlador iniciado.

O AuthClient valida a identidade devolvida pelo
servidor e associa uma conta SQLite local.

Cada login cria uma chave privada de sessao.

O controlador devolve AuthenticatedUser.

Um novo login nao pode substituir uma sessao
existente nem um ciclo WebSocket por limpar.

### 62.11.5 - Ligacao WebSocket

connect(synchronize=False) inicia apenas o
ciclo de transporte WebSocket.

O valor predefinido permanece False.

connect(synchronize=True) inicia tambem o
coordenador de sincronizacao.

A aplicacao deve utilizar synchronize=True
para o ciclo funcional completo.

connect() agenda as tarefas e nao aguarda ONLINE.

Pedidos concorrentes com o mesmo modo sao
idempotentes durante o ciclo ativo.

Nao e permitido alterar o modo de sincronizacao
de uma ligacao existente.

As credenciais pertencem exclusivamente a sessao
associada ao controlador.

### 62.11.6 - Sincronizacao inicial e incremental

Se a conta nao possuir um cursor persistido,
o coordenador inicia uma sincronizacao integral.

Quando existe um cursor valido, o checkpoint
e reutilizado.

A sincronizacao incremental ocorre apos a
inicializacao e durante a recuperacao da ligacao.

Os eventos WebSocket apenas notificam a necessidade
de sincronizacao.

REST continua a ser a fonte de verdade.

Os eventos WebSocket nao escrevem diretamente
na cache SQLite nem alteram diretamente o cursor.

### 62.11.7 - Estados globais

- DISCONNECTED
- AUTHENTICATING
- CONNECTING
- SYNCHRONIZING
- ONLINE
- RECONNECTING
- RESYNC_REQUIRED
- AUTH_REQUIRED
- STOPPED

Fluxo nominal:

    DISCONNECTED
        -> AUTHENTICATING
        -> CONNECTING
        -> SYNCHRONIZING
        -> ONLINE

Fluxo de recuperacao:

    ONLINE
        -> RECONNECTING
        -> SYNCHRONIZING
        -> ONLINE

ONLINE exige:

- Sessao autenticada valida.
- Ligacao WebSocket ativa.
- Coordenador de sincronizacao ativo.
- Recuperacao confirmada para a geracao atual.
- Ausencia de encerramento ou falha de sincronizacao.

ONLINE nao garante a inexistencia de novas
alteracoes no servidor apos a ultima leitura.

RESYNC_REQUIRED esta definido no modelo,
mas a recuperacao automatica de cursores
invalidos permanece reservada para outra etapa.

### 62.11.8 - Reconexao

O supervisor gere heartbeat, detecao de falhas,
reconexao automatica, backoff exponencial com
jitter e identificacao da geracao da ligacao.

O checkpoint persistido e preservado.

O backoff apenas e reinicializado depois de
confirmada a recuperacao da geracao atual.

O controlador deixa de apresentar ONLINE quando
a ligacao ou autenticacao deixa de ser valida.

### 62.11.9 - Expiracao da sessao

Existe um temporizador assincrono por sessao,
baseado no relogio monotonico de SessionTokens.

Nao existe polling periodico de validade.

A expiracao invalida o acesso a sessao e inicia
o encerramento da sincronizacao e WebSocket.

O estado passa a AUTH_REQUIRED.

A conta local, cache e checkpoint sao preservados.

A revogacao remota e tentada no logout ou stop.

Um temporizador antigo nao pode invalidar uma
nova sessao.

A renovacao automatica JWT permanece pendente.

### 62.11.10 - Encerramento

logout() encerra o ciclo autenticado, mantendo
o controlador iniciado.

stop() encerra os recursos e torna a instancia
terminalmente STOPPED.

Ordem de encerramento completo:

1. Invalidar a associacao privada da sessao.
2. Cancelar o temporizador de expiracao.
3. Cancelar e aguardar o coordenador.
4. Encerrar o supervisor WebSocket e tarefas.
5. Revogar a sessao REST.
6. Encerrar o transporte REST.

As operacoes do ciclo de vida sao serializadas.

O cancelamento do chamador nao deve interromper
uma operacao de limpeza protegida ja iniciada.

As falhas de encerramento sao comunicadas sem
expor credenciais ou diagnosticos privados.

### 62.11.11 - Recuperacao de falhas de limpeza

Uma falha de limpeza WebSocket pode manter
o supervisor para nova tentativa.

Uma instancia STOPPED pode repetir exclusivamente
a limpeza WebSocket pendente atraves de stop().

Nao pode reiniciar, reabrir REST, estabelecer
nova ligacao ou autenticar uma nova sessao.

Uma falha de revogacao ou encerramento REST
permanece registada mesmo que a limpeza
WebSocket posterior termine com sucesso.

cleanup_failed comunica falhas de encerramento
ainda nao resolvidas ou nao recuperaveis.

### 62.11.12 - Testes implementados

| Grupo | Testes |
| --- | ---: |
| Observacao do supervisor | 12 |
| Inicializacao automatica | 9 |
| ClientEngine - estrutura base | 13 |
| ClientEngine - autenticacao | 11 |
| ClientEngine - WebSocket | 14 |
| ClientEngine - sincronizacao | 14 |
| ClientEngine - expiracao | 9 |
| ClientEngine - encerramento | 8 |
| Total adicional do ponto 62.11 | 90 |

Total especifico do ClientEngine: 69.

Regressao WebSocket e ClientEngine: 695 testes.

Totais acumulados:

- Servidor: 490.
- Cliente anterior ao WebSocket: 820.
- WebSocket e ClientEngine: 695.
- Total do cliente: 1515.
- Total acumulado do projeto: 2005.

Estes totais representam a soma das validacoes
realizadas nas diferentes etapas.

Nao representam ainda uma unica execucao integral
de todos os testes do projeto.

Os testes do ClientEngine utilizam transportes
simulados, tarefas assincronas reais e
armazenamento SQLite temporario.

### 62.11.13 - Ficheiros principais

Implementacao:

- Client/engine.py
- Client/websocket_supervisor.py
- Client/sync_coordinator.py
- Client/sync.py

Testes:

- tests/client/test_client_lifecycle_status.py
- tests/client/test_sync_coordinator_initialization.py
- tests/client/test_client_engine.py
- tests/client/test_client_engine_auth.py
- tests/client/test_client_engine_websocket.py
- tests/client/test_client_engine_sync.py
- tests/client/test_client_engine_expiration.py
- tests/client/test_client_engine_cleanup.py

### 62.11.14 - Independencia das interfaces

ClientEngine nao depende de PySide6, React ou
outra tecnologia de apresentacao.

Uma futura aplicacao Desktop pode utilizar
o controlador com integracao do event loop.

Uma futura aplicacao React pode comunicar
com um gateway Python que utilize ClientEngine.

O gateway exigira isolamento de sessoes,
credenciais, tarefas e armazenamento.

O gateway e as interfaces graficas nao fazem
parte da implementacao atual.

### 62.11.15 - Limites e etapas seguintes

Continuam pendentes:

- Testes ponta a ponta com servidor real.
- Regressao integral do projeto.
- Renovacao automatica JWT.
- Recuperacao automatica de cursores invalidos.
- Repeticao automatica de falhas REST.
- Integracao com interfaces graficas.
- Commit e push autorizados.

Nenhuma alteracao ao servidor de producao
foi necessaria nesta etapa.

Proxima etapa:

62.12 - Testes unitarios e de integracao.

A integracao real deve utilizar um ambiente
isolado, base de dados temporaria e porta 8001.

A porta 8000 e o servico de producao nao devem
ser utilizados para testes de integracao.

---

## Ponto 62.12 - Testes unitarios e de integracao

### 62.12.1 - Objetivo

Validar o ClientEngine e todos os componentes
anteriores atraves de testes unitarios,
testes de integracao e testes ponta a ponta
com uma instancia real do servidor VCCChat.

A implementacao do cliente e do servidor
permaneceu inalterada durante esta etapa.

### 62.12.2 - Ambiente de testes

Foi reutilizado o runner existente:

`scripts/run_tests.sh`

O ambiente de testes utiliza:

- Python 3.13.5.
- pytest 9.2.0.
- websockets 17.4.
- httpx 0.29.0.
- aiosqlite 0.22.1.
- Uvicorn com um worker.
- Servidor HTTP em 127.0.0.1:8001.
- Ligacoes WebSocket reais.
- Base de dados SQLite temporaria.
- Migracoes Alembic ate c62a4f901bde.
- Segredo JWT exclusivo de cada execucao.
- Bases de dados locais isoladas para os testes.

O servidor de producao na porta 8000
nao foi utilizado.

O runner encerra o servidor temporario
e remove o respetivo ambiente no final.

### 62.12.3 - Novos modulos de integracao

Foram adicionados sete modulos em tests/client.

| Modulo | Testes |
| --- | ---: |
| test_client_engine_integration.py | 3 |
| test_client_engine_auth_integration.py | 5 |
| test_client_engine_initial_sync_integration.py | 5 |
| test_client_engine_realtime_integration.py | 5 |
| test_client_engine_reconnection_integration.py | 4 |
| test_client_engine_isolation_integration.py | 4 |
| test_client_engine_shutdown_integration.py | 5 |
| Total | 31 |

Todos os 31 casos foram aprovados
na regressao integral.

### 62.12.4 - Infraestrutura e ligacao

Foram validados:

- Rejeicao de credenciais invalidas.
- Autenticacao REST real.
- Autenticacao WebSocket real.
- Ligacao sem sincronizacao.
- Inicializacao automatica da cache.
- Transicao para ONLINE apos sincronizacao.
- Persistencia do checkpoint.

### 62.12.5 - Autenticacao e sessoes

Foram validados:

- Recuperacao apos tentativa de login invalida.
- Revogacao real do access token.
- Revogacao real do refresh token.
- Reutilizacao de contas locais.
- Preservacao do checkpoint apos logout.
- Recuperacao incremental apos novo login.
- Sessoes simultaneas independentes.
- Ausencia das credenciais testadas nos ficheiros SQLite.

### 62.12.6 - Sincronizacao inicial

Foram validados:

- Recuperacao de conversas privadas.
- Recuperacao de conversas de grupo.
- Recuperacao de conversas vazias.
- Paginacao com um e dois elementos.
- Recuperacao de mensagens enviadas e recebidas.
- Recuperacao de estados delivered e read.
- Privacidade dos estados do destinatario.
- Recuperacao de mensagens eliminadas sem conteudo.
- Persistencia da cache apos encerramento.

### 62.12.7 - Mensagens em tempo real

Foram validados:

- Rececao automatica de novas mensagens.
- Recuperacao de novas conversas.
- Atualizacao de estados delivered e read.
- Atualizacao de mensagens eliminadas.
- Avanco do checkpoint.
- Preservacao da geracao da ligacao WebSocket.
- Preservacao do estado ONLINE.

O WebSocket continua a funcionar como
mecanismo de notificacao.

A API REST permanece a fonte de verdade.

Os testes nao invocam diretamente
a sincronizacao incremental.

Foi configurado um intervalo periodico
de 120 segundos.

As alteracoes foram recuperadas dentro
do limite de 30 segundos dos testes,
antes da sincronizacao periodica.

Este limite nao constitui uma medicao
de latencia nem um compromisso de desempenho.

### 62.12.8 - Reconexao e recuperacao

Foram validados:

- Interrupcao abrupta de uma ligacao TCP real.
- Transicao para RECONNECTING.
- Execucao do backoff.
- Preservacao da cache durante a interrupcao.
- Preservacao do cursor durante a interrupcao.
- Reconexao automatica.
- Preservacao da sessao autenticada.
- Incremento da geracao da ligacao.
- Recuperacao incremental paginada.
- Recuperacao de mensagens recebidas offline.
- Recuperacao de novas conversas.
- Recuperacao de eliminacoes e estados read.
- Tres interrupcoes consecutivas.
- Reinicializacao do backoff apos recuperacao.
- Rececao de mensagens depois da reconexao.
- Regresso ao estado ONLINE.

A interrupcao TCP foi limitada a ligacoes
com o servidor de testes 127.0.0.1:8001.

Foi utilizado um mecanismo de controlo
do backoff exclusivamente nos testes.

O atraso original do backoff foi preservado
apos libertacao desse mecanismo.

### 62.12.9 - Isolamento entre utilizadores

Foram validados:

- Utilizadores autenticados simultaneamente.
- Bases de dados locais independentes.
- Base de dados local partilhada.
- Isolamento logico por account_id.
- Checkpoints independentes.
- Sessoes WebSocket independentes.
- Tarefas de sincronizacao independentes.
- Logout independente.
- Alternancia entre contas.
- Recuperacao da conta anterior.
- Reconciliacao de membros removidos.
- Remocao de grupos sem autorizacao da cache.
- Exclusao de novas mensagens nao autorizadas.

O isolamento por account_id nao equivale
a encriptacao da base de dados local.

A reconciliacao da remocao de membros
foi validada atraves de sincronizacao
desencadeada por uma mensagem privada posterior.

Nao foi demonstrado que a remocao,
por si so, desencadeie uma notificacao WebSocket.

### 62.12.10 - Logout e encerramento

Foram validados:

- Logout durante ONLINE.
- Stop durante ONLINE.
- Logout durante backoff.
- Stop durante backoff.
- Cancelamento de reconexoes.
- Encerramento da ligacao TCP.
- Libertacao da tarefa de expiracao.
- Libertacao das tarefas de sincronizacao.
- Libertacao das tarefas do supervisor.
- Libertacao do observador de estados.
- Revogacao real dos tokens.
- Idempotencia de logout e stop.
- Estado terminal STOPPED.
- Preservacao da cache e checkpoint.
- Recuperacao numa nova instancia do ClientEngine.
- Recuperacao de mensagens recebidas
  enquanto a instancia anterior estava encerrada.

### 62.12.11 - Regressao integral

A regressao integral foi executada
atraves do runner existente:

    bash scripts/run_tests.sh tests/ -q --tb=short -ra --durations=20

A execucao real incluiu adicionalmente
um relatorio JUnit XML temporario.

Resultados confirmados pelo pytest
e pelo relatorio JUnit:

| Componente | Testes aprovados |
| --- | ---: |
| Servidor | 490 |
| Cliente antes do WebSocket | 820 |
| WebSocket e ClientEngine | 695 |
| Novas integracoes reais | 31 |
| Total cliente | 1546 |
| Total projeto | 2036 |

Resultado integral:

- 2036 testes aprovados.
- 0 testes falhados.
- 0 erros.
- 0 testes ignorados.
- 0 identificadores duplicados.
- 0 testes nao classificados.
- Codigo de saida do runner: 0.
- Duracao pytest: 2000.92 segundos.
- Duracao pytest apresentada: 33 minutos e 20 segundos.

Inventario:

- 35 modulos de testes do servidor.
- 56 modulos de testes do cliente.
- 91 modulos de testes no total.
- 154 ficheiros Python com sintaxe validada.

Os 31 novos testes reais estao incluidos
nos 1546 testes do cliente.

Nao devem ser somados novamente
ao total de 2036 testes.

### 62.12.12 - Integridade e isolamento

A regressao integral confirmou:

- Integridade da base de dados SQLite do servidor.
- Validacao das migracoes Alembic.
- Preservacao dos hashes de codigo anteriores.
- Ausencia de alteracoes inesperadas no Git.
- Preservacao do runner.
- Preservacao das dependencias.
- Encerramento do servidor temporario.
- Remocao do ambiente temporario.
- Porta 8001 novamente disponivel.
- Servico de producao ativo.
- PID 794 do servidor de producao inalterado.

Nao foi realizado commit nem push.

### 62.12.13 - Desempenho observado

Os dois testes mais demorados foram:

| Teste | Duracao |
| --- | ---: |
| test_wh01_server_heartbeat_and_valid_pong | 60.10 s |
| test_wh02_heartbeat_timeout_and_cleanup | 40.12 s |

Os tempos de espera do heartbeat
poderao ser analisados numa etapa futura.

Nao foram alterados os testes existentes
para reduzir artificialmente a duracao.

A regressao foi executada sequencialmente.

### 62.12.14 - Limites e etapas seguintes

Os testes reais foram executados
num ambiente local isolado.

Ainda nao foram validados nesta etapa:

- Ligacoes remotas atraves de Cloudflare.
- Falha completa da rede do dispositivo.
- Recuperacao do ClientEngine apos reinicio real do servidor.
- Renovacao automatica JWT no cliente.
- Recuperacao automatica de cursores invalidos.
- Repeticao automatica de falhas REST.
- Encriptacao da base de dados local.
- Integracao com interfaces graficas.

A recuperacao apos encerramento da aplicacao
foi simulada com instancias distintas do ClientEngine,
sem reiniciar um processo de interface grafica.

Os resultados confirmam os cenarios testados
e nao constituem uma garantia de ausencia
de falhas em todos os ambientes de producao.

### 62.12.15 - Conclusao

Os testes unitarios e de integracao
previstos para o ponto 62.12 foram aprovados.

O ClientEngine foi validado com transportes
REST e WebSocket reais, autenticacao,
sincronizacao inicial e incremental,
reconexao, isolamento de contas e encerramento.

A regressao integral confirmou 2036 testes
aprovados, sem falhas, erros ou skips.

Proxima etapa:

62.13 - Documentacao e validacao final.
