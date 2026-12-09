# VCCChat - Contrato de sincronização do cliente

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

### Roadmap restante da Fase 6.3

| Ponto | Descrição | Estado |
|---|---|---|
| 61 | Sincronização incremental | Pendente |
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

A execução conjunta dos 1004 testes permanece pendente
até à regressão integral prevista no ponto 68.

### 24.14. Limitações e próximos passos

A sincronização inicial utiliza recolha sequencial
e mantém os snapshots completos em memória.

Ainda não existem limites globais de tamanho
dos snapshots ou duração da operação completa.

O checkpoint persistido permite recuperar alterações
posteriores através do feed incremental do servidor.

A recuperação incremental automática ainda
não está implementada no cliente.

A conclusão de full_sync não significa que
o cliente possa transitar diretamente para ONLINE.

Permanecem pendentes:

- Ponto 61: sincronização incremental automática.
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
