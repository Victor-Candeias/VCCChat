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

Estado: Em desenvolvimento.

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

A integração efetiva com os endpoints do servidor
permanece pendente.

A regressão integral dos 729 testes permanece pendente.

#### Ponto 60.2 - Continuação da sincronização inicial

Estado: Pendente.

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

- Autenticação de alto nível ainda não implementada.
- Renovação automática de JWT ainda não implementada.
- Backoff e repetição automática ainda não implementados.
- Validação dos schemas específicos da API pendente.
- Motor de sincronização inicial pendente.
- Integração WebSocket pendente.
- Testes de integração REST contra o servidor pendentes.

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
