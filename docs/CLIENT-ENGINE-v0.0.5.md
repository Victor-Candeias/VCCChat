# VCCChat ClientEngine - v0.0.5

> **Ciclo de vida atualizado - SEC-001**
>
> SYNCHRONIZING representa a recuperacao em curso.
> RESYNC_REQUIRED representa uma recuperacao mal-sucedida.
> AUTH_REQUIRED tem prioridade perante falhas de autenticacao.
> ONLINE exige a confirmacao da recuperacao da ligacao atual.
> A cache antiga nao deve ser apresentada como autorizada
> ou sincronizada enquanto a recuperacao estiver pendente.
>
> Consultar [SEC-001](SEC-001-v0.0.5.md).

## 1. Objetivo

O ClientEngine é o núcleo assíncrono do cliente Python
de referência do VCCChat.

Coordena a autenticação, comunicação REST, persistência
SQLite, sincronização, comunicação WebSocket, reconexão
e encerramento dos recursos.

Foi desenvolvido para ser reutilizado por futuras
interfaces gráficas Windows e Linux, sem dependências
diretas de frameworks gráficos.

A aplicação Android não faz parte desta implementação.

## 2. Ambiente e dependências

Ambiente validado:

- Debian GNU/Linux 13.
- Python 3.13.5.
- aiosqlite 0.22.1.
- httpx 0.29.0.
- websockets 17.4.

O cliente possui 3 dependências diretas e 6 dependências
transitivas de runtime no ambiente auditado.

Não necessita dos módulos Server, FastAPI, Uvicorn,
SQLAlchemy, Alembic ou pytest em runtime.

Também não necessita de PySide ou PyQt.

### Instalação

A partir da raiz do repositório, num ambiente virtual
Python dedicado ao cliente:

```bash
python -m pip install -r Client/requirements.txt
```

Validação da interface de linha de comandos:

```bash
python -m Client --version
python -m Client --help
```

Versão validada: VCCChat Client 0.0.5.

A compatibilidade nativa em Windows ainda deverá ser
validada nessa plataforma.

## 3. Arquitetura

| Componente | Responsabilidade |
| --- | --- |
| ClientConfig | Configuração do cliente |
| ClientEngine | Coordenação do ciclo de vida |
| Authentication | Autenticação e sessão |
| REST | Comunicação HTTP assíncrona |
| SQLite Storage | Persistência local |
| Synchronization | Sincronização inicial e incremental |
| WebSocket Transport | Comunicação em tempo real |
| WebSocket Supervisor | Supervisão e reconexão |
| Sync Coordinator | Coordenação da sincronização |

Uma interface gráfica deverá utilizar as interfaces
públicas do ClientEngine e evitar depender diretamente
dos seus detalhes internos.

## 4. Configuração

Exemplo de configuração para um servidor de testes
isolado na porta 8001.

```python
from pathlib import Path
from tempfile import TemporaryDirectory

from Client.config import ClientConfig

with TemporaryDirectory(
    prefix="vccchat-client-config-"
) as directory:

    database = Path(directory) / "client.sqlite3"

    config = ClientConfig.from_env({
        "VCCCHAT_TEST_URL":
            "http://127.0.0.1:8001",

        "VCCCHAT_CLIENT_DATABASE_PATH":
            str(database),
    })

    print(config.api_url)
    print(config.websocket_url)
    print(config.database_path)
```

Endpoints resultantes:

- REST: http://127.0.0.1:8001/api/v1
- WebSocket: ws://127.0.0.1:8001/api/v1/ws

Variáveis utilizadas:

| Variável | Responsabilidade |
| --- | --- |
| VCCCHAT_TEST_URL | URL do servidor de testes |
| VCCCHAT_CLIENT_DATABASE_PATH | Caminho da base de dados local |

O exemplo destina-se exclusivamente ao ambiente
de testes local.

A porta 8000 corresponde ao servidor de produção
e não deverá ser utilizada para estes exemplos.

Para aplicações reais, utilizar um caminho de
armazenamento persistente apropriado e comunicação
segura através de HTTPS e WSS.

Não guardar palavras-passe diretamente no código.

## 5. Interface pública

As assinaturas seguintes foram obtidas diretamente
da implementação durante a preparação deste documento.

```text
ClientEngine(config: Client.config.ClientConfig, *, transport: httpx.AsyncBaseTransport | None = None)
async def start(self)
async def login(self, username: str, password: str) -> Client.auth.AuthenticatedUser
async def connect(self, *, synchronize: bool = False)
async def wait_for_status(self, *, after_revision: int) -> Client.engine.ClientEngineStatus
async def logout(self) -> bool
async def stop(self)
```

O parâmetro opcional transport permite fornecer
um transporte HTTP compatível com a implementação.

### Métodos assíncronos

| Método | Responsabilidade |
| --- | --- |
| start | Inicializar os recursos |
| login | Autenticar um utilizador |
| connect | Estabelecer a ligação |
| wait_for_status | Aguardar alteração de estado |
| logout | Terminar a sessão |
| stop | Encerrar os recursos |

O método login retorna um AuthenticatedUser.

O método connect possui o parâmetro synchronize,
cujo valor predefinido é False.

O método wait_for_status recebe after_revision e
retorna um ClientEngineStatus.

O método logout possui retorno booleano.

### Propriedades públicas

As seguintes propriedades são de leitura:

| Propriedade | Informação |
| --- | --- |
| config | Configuração |
| status | Snapshot do estado |
| state | Estado do ciclo de vida |
| started | Indicador de inicialização |
| is_authenticated | Indicador de autenticação |
| user | Utilizador autenticado |
| is_connected | Indicador de ligação |
| is_online | Indicador de disponibilidade online |

Uma interface gráfica não deverá alterar diretamente
estas propriedades.

## 6. Exemplo completo de utilização

Pré-condições:

- Servidor de testes isolado disponível na porta 8001.
- Conta de testes previamente criada.
- Dependências do cliente instaladas.
- Não utilizar credenciais reais de produção.

O exemplo utiliza um diretório temporário para evitar
alterar uma base de dados existente.

```python
import asyncio
from getpass import getpass
from pathlib import Path
from tempfile import TemporaryDirectory

from Client.config import ClientConfig
from Client.engine import ClientEngine


async def main():
    username = input("Utilizador de testes: ")
    password = getpass("Password de testes: ")

    with TemporaryDirectory(
        prefix="vccchat-client-example-"
    ) as directory:

        database = (
            Path(directory) / "client.sqlite3"
        )

        config = ClientConfig.from_env({
            "VCCCHAT_TEST_URL":
                "http://127.0.0.1:8001",

            "VCCCHAT_CLIENT_DATABASE_PATH":
                str(database),
        })

        engine = ClientEngine(config)

        try:
            await engine.start()

            await engine.login(
                username,
                password,
            )

            await engine.connect(
                synchronize=True,
            )

            print("State:", engine.state)

            print(
                "Authenticated:",
                engine.is_authenticated,
            )

            print(
                "Online:",
                engine.is_online,
            )

            logout_result = await engine.logout()

            print(
                "Logout result:",
                logout_result,
            )

        finally:
            await engine.stop()


if __name__ == "__main__":
    asyncio.run(main())
```

A chamada connect não deve ser interpretada
isoladamente como garantia de disponibilidade
online permanente.

A aplicação deverá acompanhar o estado do cliente.

O exemplo demonstra o ciclo de utilização.
Não implementa uma interface gráfica nem mantém
uma sessão interativa de chat.

A base de dados temporária é removida no final.

## 7. Estados do ciclo de vida

Estados confirmados diretamente na implementação:

| Estado | Descrição |
| --- | --- |
| DISCONNECTED | Cliente desligado |
| AUTHENTICATING | Autenticação em curso |
| CONNECTING | Ligação em estabelecimento |
| SYNCHRONIZING | Sincronização em curso |
| ONLINE | Cliente online |
| RECONNECTING | Reconexão em curso |
| RESYNC_REQUIRED | Necessária nova sincronização |
| AUTH_REQUIRED | Necessária autenticação |
| STOPPED | Cliente encerrado |

Uma aplicação não deverá assumir que uma sessão
autenticada implica necessariamente uma ligação
online disponível.

A interface deverá distinguir autenticação,
conectividade e disponibilidade online.

## 8. Monitorização do estado

O ClientEngine disponibiliza um snapshot do estado
através da propriedade status.

A revisão permite aguardar uma alteração relativamente
a um snapshot anteriormente observado.

```python
async def observe_status(engine, publish):
    snapshot = engine.status

    publish(snapshot)

    while True:
        snapshot = await engine.wait_for_status(
            after_revision=snapshot.revision,
        )

        publish(snapshot)
```

O callback publish deverá ser uma função síncrona
que encaminha o estado para a aplicação.

Numa interface gráfica, o encaminhamento deverá
respeitar as regras da thread gráfica.

O observador deverá ser cancelado durante o
encerramento da aplicação.

### Cancelamento controlado

```python
import asyncio


async def cancel_observer(task):
    task.cancel()

    try:
        await task
    except asyncio.CancelledError:
        pass
```

### Limite de tempo de espera

Quando for necessário limitar o tempo de espera
por uma alteração de estado, poderá ser utilizado
asyncio.wait_for.

```python
import asyncio


async def wait_for_status_change(engine):
    snapshot = engine.status

    return await asyncio.wait_for(
        engine.wait_for_status(
            after_revision=snapshot.revision,
        ),
        timeout=30,
    )
```

Uma alteração de estado não significa necessariamente
que o cliente passou a estar online.

A aplicação deverá analisar o novo snapshot.

## 9. Sincronização e persistência

A implementação disponibiliza:

- Sincronização inicial.
- Sincronização incremental persistente.
- Gestão de checkpoints.
- Recuperação da sincronização.
- Reconciliação dos dados.
- Isolamento dos dados locais por conta.

O SQLite é utilizado para a persistência local.

O ClientEngine coordena os componentes envolvidos
no funcionamento normal do cliente.

A aplicação deverá evitar modificar diretamente
os dados internos utilizados pela sincronização.

Documentação complementar:

[CLIENT-SYNC-v0.0.5](CLIENT-SYNC-v0.0.5.md).

## 10. WebSocket e reconexão

O cliente disponibiliza:

- Transporte WebSocket.
- Autenticação WebSocket.
- Processamento de eventos em tempo real.
- Heartbeat.
- Supervisão da ligação.
- Política de reconexão.
- Coordenação da recuperação e sincronização.

Durante RECONNECTING, a aplicação deverá indicar
que a ligação está em recuperação.

Durante RESYNC_REQUIRED, deverá indicar que os dados
podem necessitar de sincronização.

Durante AUTH_REQUIRED, deverá solicitar autenticação
quando apropriado.

A aplicação não deverá implementar ciclos paralelos
de reconexão que interfiram com o supervisor interno.

A reconexão não garante disponibilidade do servidor
nem recuperação imediata de todas as falhas.

## 11. Encerramento controlado

Os métodos logout e stop têm responsabilidades
distintas.

- logout termina a sessão autenticada.
- stop encerra os recursos do ClientEngine.

O encerramento deverá ser protegido por finally.

```python
async def run_client(engine, operation):
    try:
        await engine.start()
        await operation(engine)
    finally:
        await engine.stop()
```

Não assumir que stop equivale a logout.

A aplicação deverá decidir se pretende terminar
explicitamente a sessão antes de encerrar.

As exceções e problemas de limpeza de recursos
não deverão ser ignorados silenciosamente.

## 12. Integração com futuras interfaces gráficas

Arquitetura recomendada:

```text
Windows / Linux Desktop UI
            |
            v
Application Controller
            |
            v
       ClientEngine
            |
    +-------+--------+
    |       |        |
   REST   SQLite  WebSocket
```

A interface gráfica deverá:

- Manter o ClientEngine separado da apresentação.
- Integrar corretamente o event loop asyncio.
- Não bloquear a thread gráfica com operações de rede.
- Consumir os estados públicos do cliente.
- Encaminhar atualizações para a thread gráfica.
- Tratar erros e expiração da sessão.
- Cancelar observadores próprios no encerramento.
- Aguardar stop antes de terminar o event loop.
- Evitar aceder diretamente a componentes privados.

A escolha do framework gráfico será realizada
numa fase posterior.

A implementação do cliente Python não depende
dessa escolha.

## 13. Segurança e privacidade

- Não incluir credenciais no código-fonte.
- Não escrever tokens ou palavras-passe em logs.
- Utilizar HTTPS e WSS em ambientes reais.
- Proteger o ficheiro SQLite local.
- Não partilhar bases de dados entre processos
  sem uma estratégia de concorrência adequada.
- Utilizar contas de testes em ambientes isolados.
- Não assumir que os dados SQLite estão encriptados.
- Não assumir que existe encriptação ponta a ponta.

A independência do cliente não constitui uma
auditoria integral de segurança.

## 14. Validação

Resultados anteriormente confirmados:

| Conjunto de testes | Aprovados |
| --- | ---: |
| Servidor | 490 |
| Cliente | 1546 |
| Total | 2036 |

- Falhas: 0.
- Erros: 0.
- Skips: 0.
- Regressão integral: 2000.92 segundos.
- Regressão das interfaces públicas: 176 testes.
- Módulos do cliente importados isoladamente: 15.
- Dependências diretas de runtime: 3.
- Dependências transitivas de runtime: 6.

As validações independentes abrangeram:

- Configuração.
- Persistência SQLite.
- Integridade da base de dados.
- Foreign keys.
- Ciclo de vida REST.
- Ciclo de vida WebSocket.
- Política de reconexão.
- Ciclo de vida ClientEngine.
- Independência do código Server.
- Independência de frameworks gráficos.

Os 176 testes das interfaces públicas reutilizam
testes existentes e não aumentam o total de 2036.

A auditoria das dependências utilizou pacotes
previamente validados num ambiente independente.

Não envolveu downloads, instalação de raiz
a partir de PyPI ou novas ligações de rede.

Os seis exemplos Python deste documento foram
validados sintaticamente durante a sua criação.

Os exemplos de autenticação e comunicação com o
servidor não foram executados nesta etapa documental.

### Validação técnica final

A etapa 62.13.6 foi concluída com sucesso.

- Ficheiros do repositório auditados: 185.
- Ficheiros Python validados sintaticamente: 154.
- Métodos públicos validados: 6.
- Propriedades públicas de leitura validadas: 8.
- Estados do ciclo de vida validados: 9.
- Exemplos Python validados sintaticamente: 6.
- Integridade dos manifestos SHA-256 confirmada.
- Servidor de produção: inalterado.

Durante o encerramento foi removida uma linha vazia
adicional no final de Client/websocket.py.
A árvore sintática, as posições do código, as instruções,
as constantes, as tabelas de linhas e de exceções foram
preservadas em 49 objetos de código compilado.

Os restantes 184 ficheiros permaneceram inalterados
durante essa correção de formatação.

Os resultados dos 2036 testes anteriormente aprovados
foram preservados. Não foi executada uma nova regressão
integral durante as etapas de encerramento.

O encerramento formal fica registado no commit local
de encerramento da fase 6.3.

## 15. Limitações e trabalho futuro

- Interface gráfica desktop ainda não implementada.
- Aplicação Android ainda não implementada.
- Compatibilidade nativa em Windows por validar.
- Avaliação de desempenho e memória por aprofundar.
- Instalação de raiz a partir de PyPI por validar
  separadamente da auditoria isolada já realizada.

## 16. Documentação relacionada

- [README](../README.md)
- [CHANGELOG](../CHANGELOG.md)
- [CLIENT-SYNC-v0.0.5](CLIENT-SYNC-v0.0.5.md)
- [SYNC-v0.0.5](SYNC-v0.0.5.md)
- [API-v0.0.4](API-v0.0.4.md)
