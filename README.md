# VCCChat

> **v0.0.5 — Atualização de segurança SEC-001**
>
> Cursores V3 associados a gerações persistentes.
> Recuperação automática e rotação após restauro implementadas.
> SEC-001 aprovada: 187 verificações específicas e 68 novos testes permanentes aprovados.
> Regressões finais: 527 testes Server e 1 577 testes Client, 2 104 aprovados no total.
> Deployment em produção pendente. A versão em produção continua a ser a v0.0.4.1.
>
> [Documentação SEC-001](docs/SEC-001-v0.0.5.md)

**VCCChat — Private. Secure. Connected.**

VCCChat é uma aplicação de comunicação e mensagens
instantâneas multiplataforma, desenvolvida em Python,
com uma arquitetura cliente-servidor independente,
modular e self-hosted.

O projeto pretende disponibilizar uma alternativa
privada às aplicações de mensagens tradicionais,
permitindo maior controlo sobre a infraestrutura,
os dados e a comunicação entre utilizadores.

## Versão atual

**v0.0.4.1**

Versão corretiva da API de conversas e mensagens,
com eliminação de endpoints duplicados e novos
testes automatizados de regressão.

## Funcionalidades implementadas

- Autenticação de utilizadores.
- JWT e Refresh Tokens.
- Password hashing com Argon2id.
- Gestão de sessões.
- Conversas privadas e de grupo.
- Gestão de participantes e permissões.
- Envio de mensagens de texto.
- Histórico com paginação por cursor.
- Idempotência através de client_message_id.
- Confirmação de receção e leitura.
- Estados individuais por destinatário.
- Eliminação lógica de mensagens.
- Persistência após reinício do servidor.
- API REST com 24 operações.
- Documentação Swagger/OpenAPI.
- 81 testes automatizados na versão estável.

## Desenvolvimento v0.0.5

Branch: `feature/v0.0.5-websockets`

Funcionalidades implementadas em desenvolvimento:

- WebSocket Connection Manager.
- Autenticação JWT em ligações WebSocket.
- Distribuição de eventos em tempo real.
- Confirmações de entrega e leitura em tempo real.
- Eliminação de mensagens em tempo real.
- Heartbeat e deteção de desconexões.
- Sincronização REST paginada.
- Sincronização incremental persistente.
- Checkpoints de sincronização.
- Cursores encriptados com AES-256-GCM.
- Retenção automática de eventos.
- Recuperação após expiração de cursores.
- Atomicidade entre dados e eventos incrementais.
- Proteção de autorizações concorrentes.
- Persistência após reinício.
- Tratamento centralizado de erros SQLAlchemy.
- Recuperação HTTP após falhas transacionais.

A implementação da Fase 6.2 foi validada através da regressão integral V2.

Suite de testes: 490 testes automatizados aprovados em 2026-12-09.

A versão estável continua a ser a v0.0.4.1.

### Fase 6.3 - Reconexão e sincronização do cliente

Estado: Em desenvolvimento.

- Contrato de sincronização definido.
- Estrutura base do núcleo funcional do cliente Python implementada.
- Configuração independente e imutável.
- Estados do cliente e interface CLI inicial.
- Validação de HTTPS, WSS e isolamento dos testes.
- 95 testes automatizados do cliente aprovados.
- Persistência local SQLite implementada (schema V2).
- Isolamento de contas, servidores e dados locais.
- Persistência de conversas, mensagens e estados.
- Cursores opacos e revisão persistente contra ABA.
- Operações locais de sincronização completa e incremental atómicas.
- Recuperação após cancelamento e terminação abrupta.
- Cliente HTTP REST assíncrono implementado.
- Comunicação HTTP através de HTTPX.
- Validação TLS e proteção de caminhos REST.
- Gestão de timeouts e erros de comunicação.
- Autenticação HTTP Bearer.
- 36 testes específicos do cliente REST aprovados.
- Serviço de autenticação AuthClient implementado.
- Modelos imutáveis de utilizador, tokens e sessão.
- Login e logout assíncronos.
- Confirmação da identidade através de REST.
- Gestão de tokens exclusivamente em memória.
- Associação opcional da sessão à conta SQLite local.
- Preservação da cache e checkpoint após novo login.
- Serialização de operações de autenticação.
- Isolamento de sessões por servidor e utilizador.
- Configuração do transporte REST apenas de leitura.
- Revogação de access e refresh tokens validada.
- 66 novos testes de autenticação e segurança aprovados.
- 10 testes de integração REST real aprovados.
- Motor de sincronização inicial implementado e validado.
- Modelos de validação das respostas REST de sincronização.
- Obtenção de checkpoints opacos do servidor.
- Paginação completa de conversas e mensagens.
- Recuperação de estados de entrega, leitura e mensagens eliminadas.
- Construção de snapshots completos.
- Persistência atómica de snapshots, cursores e revisões.
- Proteção contra conflitos de sincronização e duplicações.
- Serialização de sincronizações na sessão autenticada.
- Proteção contra mudanças de sessão durante operações em espera.
- Validação de rollback e cancelamento antes e depois do COMMIT.
- 8 testes de integração real da sincronização inicial aprovados.
- 209 novos testes do motor de sincronização inicial aprovados.
- Motor de sincronização incremental implementado e validado.
- Validação dos sete tipos de eventos incrementais.
- Paginação do feed incremental com cursores opacos.
- Reconciliação seletiva das conversas afetadas.
- Atualização atómica dos dados e checkpoints por página.
- Recuperação após falhas, cancelamento e limite de páginas.
- Proteção contra conflitos de revisão e ciclos de cursores.
- Isolamento entre utilizadores e servidores.
- Sincronização de mensagens, entrega, leitura e eliminação lógica.
- Reconciliação após remoção e readmissão de participantes.
- Persistência dos checkpoints entre sessões autenticadas.
- 292 novos testes unitários incrementais aprovados.
- 14 novos testes de integração incremental real aprovados.
- 306 novos testes de sincronização incremental aprovados.
- 820 testes automatizados do cliente aprovados.
- Suite global com 1310 testes identificados.
- WebSockets do cliente, heartbeat, reconexão e renovação automática JWT planeados.
- Recuperação automática de cursores inválidos ou expirados planeada.
- Neste marco histórico, a execução conjunta dos 1310 testes ainda estava pendente. A regressão final da versão corrigida aprovou 2 104 testes nas suites Server e Client.

#### Arquitetura das aplicações cliente

O cliente Python constitui o núcleo funcional da futura
aplicação VCCChat Desktop para Windows e Linux.

A interface gráfica será desenvolvida com PySide6 (Qt).

A lógica de negócio, autenticação, comunicação REST,
WebSocket, sincronização, reconexão e armazenamento
será independente da interface gráfica.

A aplicação Android será desenvolvida separadamente,
utilizando o protocolo VCCChat e o cliente Python
como referência.

A interface gráfica Desktop e a aplicação Android
ainda não estão implementadas.

### Cliente Python - Fase 6.3

O VCCChat disponibiliza um cliente de referência em Python,
independente da implementação do servidor e de frameworks
gráficos.

O ClientEngine constitui o núcleo reutilizável para futuras
aplicações desktop Windows e Linux.

#### Funcionalidades implementadas

- Configuração e gestão do estado do cliente.
- Autenticação e gestão do ciclo de vida da sessão.
- Comunicação REST assíncrona.
- Persistência local SQLite.
- Isolamento dos dados locais por conta.
- Sincronização inicial e incremental persistente.
- Recuperação e reconciliação da sincronização.
- Transporte e autenticação WebSocket.
- Processamento de eventos em tempo real.
- Heartbeat e monitorização da ligação.
- Supervisão WebSocket e políticas de reconexão.
- Coordenação dos processos de sincronização.
- ClientEngine para gestão do ciclo de vida do cliente.
- Recuperação após falhas de comunicação.
- Tratamento da expiração da sessão.
- Encerramento controlado dos recursos.

#### Arquitetura

| Componente | Responsabilidade |
| --- | --- |
| ClientEngine | Coordenação do ciclo de vida |
| Authentication | Autenticação e gestão da sessão |
| REST | Comunicação com a API HTTP |
| SQLite Storage | Persistência local e isolamento por conta |
| Synchronization | Sincronização inicial e incremental |
| WebSocket Transport | Comunicação em tempo real |
| WebSocket Supervisor | Supervisão e reconexão |
| Sync Coordinator | Coordenação da sincronização |

#### Dependências

Ambiente validado: Python 3.13.5.

| Dependência direta | Versão validada |
| --- | --- |
| aiosqlite | 0.22.1 |
| httpx | 0.29.0 |
| websockets | 17.4 |

Instalação das dependências do cliente:

`python -m pip install -r Client/requirements.txt`

A auditoria identificou 3 dependências diretas e
6 dependências transitivas, totalizando 9 dependências
de runtime.

O cliente não necessita dos componentes do servidor,
de frameworks gráficos ou do pytest em runtime.

#### Interface de linha de comandos

- Versão: `python -m Client --version`
- Ajuda: `python -m Client --help`

Versão validada: VCCChat Client 0.0.5.

#### Validação da fase 6.3

| Conjunto de testes | Aprovados |
| --- | ---: |
| Servidor | 490 |
| Cliente | 1546 |
| Total | 2036 |

- Falhas: 0.
- Erros: 0.
- Skips: 0.
- Regressão integral: 2000.92 segundos.
- Regressão das interfaces públicas: 176 testes aprovados.
- Importação independente dos 15 módulos: validada.
- Compatibilidade das dependências: validada.
- Persistência e integridade SQLite: validadas.
- Ciclos de vida REST e WebSocket: validados.
- Ciclo de vida do ClientEngine: validado.
- Política de reconexão: validada.
- Independência do servidor: validada.
- Independência de frameworks gráficos: validada.

Os 176 testes das interfaces públicas reutilizam testes
existentes e não aumentam o total de 2036 testes.

A auditoria das dependências foi realizada num ambiente
Python isolado, sem system site-packages, utilizando
pacotes previamente validados.

Não foram realizados downloads, instalações de raiz
a partir de PyPI ou novas ligações de rede nessa auditoria.

Documentação da sincronização:

[CLIENT-SYNC-v0.0.5](docs/CLIENT-SYNC-v0.0.5.md).

Documentação detalhada de utilização do ClientEngine:

[CLIENT-ENGINE-v0.0.5](docs/CLIENT-ENGINE-v0.0.5.md).

A validação técnica final da fase 6.3 foi concluída com sucesso.

O encerramento formal desta fase fica registado no commit local de encerramento.

As interfaces gráficas Windows, Linux e Android não
fazem parte desta entrega. A compatibilidade nativa
em Windows permanece por validar.

## Arquitetura atual

| Componente | Tecnologia |
|---|---|
| Linguagem | Python 3.13 |
| Backend | FastAPI |
| Servidor ASGI | Uvicorn |
| Workers | 1 |
| API | REST / JSON |
| Cliente HTTP | HTTPX assíncrono |
| Persistência do cliente | SQLite / aiosqlite |
| Interface Desktop planeada | PySide6 / Qt |
| Base de dados | SQLite |
| ORM | SQLAlchemy Async |
| Migrações | Alembic |
| Autenticação | JWT / Refresh Token |
| Password hashing | Argon2id |
| Sistema operativo | Debian 13 |
| Gestão do serviço | systemd |
| Testes | pytest |
| Controlo de versões | Git / GitHub |

## Infraestrutura

O servidor VCCChat é executado numa infraestrutura
Linux privada, utilizando uma arquitetura leve
e otimizada para hardware com recursos limitados.

A arquitetura atual não necessita de Docker,
PostgreSQL ou Redis.

O acesso externo através de Cloudflare Tunnel
será implementado numa fase futura.

## Executar o servidor

    source .venv/bin/activate
    python -m uvicorn Server.main:app --host 0.0.0.0 --port 8000 --workers 1

## Executar testes automatizados

    ./scripts/run_tests.sh

Os testes utilizam uma base de dados isolada
e um servidor temporário na porta 8001.

Executar a suite completa do cliente:

    ./scripts/run_tests.sh tests/client/ -q

Executar apenas a integração real de autenticação:

    ./scripts/run_tests.sh tests/client/test_auth_integration.py -v

Recolher todos os testes no ambiente isolado:

    ./scripts/run_tests.sh tests/ --collect-only -q

Executar a integração real da sincronização inicial:

    ./scripts/run_tests.sh tests/client/test_sync_integration.py -v

Executar apenas os testes de integração incremental:

    ./scripts/run_tests.sh \\
        tests/client/test_sync_incremental_integration.py \\
        tests/client/test_sync_incremental_message_status_integration.py \\
        tests/client/test_sync_incremental_membership_integration.py \\
        tests/client/test_sync_incremental_pagination_integration.py -v

A regressão do cliente realizada em 2026-12-09
confirmou 514 testes aprovados em 101.20 segundos.

A regressão de 2026-12-10 confirmou 820 testes
do cliente aprovados em 241.88 segundos.

A sincronização incremental acrescentou 306 testes,
incluindo 292 testes unitários e 14 testes de integração real.

A recolha global confirmou 1310 testes sem erros
em 4.76 segundos, incluindo 490 testes do servidor
e 820 testes do cliente.

A recolha de 1310 testes corresponde a esse marco histórico.
A regressão final da versão corrigida foi executada em duas suites,
com 527 testes Server e 1 577 testes Client aprovados (2 104 no total).

## Teste de persistência

    python scripts/test_restart_persistence.py

## Validar migrações

    alembic current
    alembic heads
    alembic check

## Documentação

- [API REST v0.0.4](docs/API-v0.0.4.md)
- [Sincronização incremental v0.0.5](docs/SYNC-v0.0.5.md)
- [Contrato de sincronização do cliente v0.0.5](docs/CLIENT-SYNC-v0.0.5.md)
- [Changelog](CHANGELOG.md)

## Roadmap

| Versão | Descrição | Estado |
|---|---|---|
| v0.0.1 | Infraestrutura inicial | Concluída |
| v0.0.2 | Base de dados SQLite | Concluída |
| v0.0.3 | Autenticação e utilizadores | Concluída |
| v0.0.4 | Conversas e mensagens REST | Concluída |
| v0.0.4.1 | Correção de endpoints duplicados | Concluída |
| v0.0.5 | WebSockets e sincronização incremental | Em desenvolvimento |
| v0.0.6 | Presença online e indicador de escrita | Planeada |
| v0.0.7 | Ficheiros e multimédia | Planeada |
| v0.0.8 | Notificações | Planeada |
| Futuro | Cloudflare Tunnel | Planeada |

## Funcionalidades futuras

- Suporte para múltiplos dispositivos.
- Reconexão e sincronização automática.
- Partilha de imagens, vídeos e documentos.
- Mensagens de áudio.
- Chamadas de voz e vídeo.
- Notificações push.
- Encriptação ponta a ponta (E2EE).
- Aplicações cliente multiplataforma.

## Plataformas previstas

- Android
- Windows
- Linux
- macOS

## Segurança e privacidade

A segurança e a privacidade são princípios
fundamentais do VCCChat.

O projeto utiliza mecanismos de autenticação,
controlo de acessos e armazenamento de dados
em infraestrutura própria.

A comunicação externa encriptada e a encriptação
ponta a ponta serão implementadas em fases futuras.

---

**VCCChat — Private. Secure. Connected.**
