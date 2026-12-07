# VCCChat

**VCCChat** é uma aplicação de comunicação e mensagens instantâneas multiplataforma, desenvolvida em Python, com uma arquitetura cliente-servidor independente, segura e escalável.

O projeto tem como objetivo disponibilizar uma alternativa privada às aplicações de mensagens tradicionais, permitindo o alojamento do servidor em infraestrutura própria (*self-hosted*), garantindo maior controlo sobre os dados, a privacidade e a comunicação entre utilizadores.

## Funcionalidades previstas

- Mensagens instantâneas em tempo real.
- Conversas privadas e de grupo.
- Partilha de imagens, vídeos e documentos.
- Envio de mensagens de áudio.
- Chamadas de voz e vídeo.
- Notificações push.
- Estado dos utilizadores (online/offline).
- Confirmação de envio, receção e leitura de mensagens.
- Histórico e sincronização de conversas.
- Encriptação ponta a ponta (E2EE).
- Autenticação segura de utilizadores.
- Funcionamento offline com sincronização automática.

## Tecnologias

| Componente | Tecnologia |
|---|---|
| Linguagem de programação | Python |
| Interface gráfica | Kivy / KivyMD |
| Backend | FastAPI |
| Comunicação em tempo real | WebSockets |
| Base de dados central | PostgreSQL |
| Base de dados local | SQLite |
| Cache e gestão de eventos | Redis |
| Notificações push | Firebase Cloud Messaging |
| Infraestrutura | Docker / Docker Compose |
| Acesso externo | Cloudflare Tunnel |
| CI/CD | GitHub Actions |
| Compilação Android | Buildozer |

## Plataformas previstas

- Android
- Windows
- Linux
- macOS

## Infraestrutura

O servidor VCCChat será alojado num servidor Linux privado, utilizando Docker para a gestão dos serviços e Cloudflare Tunnel para disponibilizar o acesso seguro através da Internet, sem necessidade de abertura de portas no router.

## Segurança e privacidade

A segurança e a privacidade são princípios fundamentais do VCCChat. O projeto prevê mecanismos de autenticação segura, comunicação encriptada, controlo de acessos e armazenamento de dados em infraestrutura própria.

## Objetivos do projeto

- Independência de plataformas de comunicação proprietárias.
- Controlo sobre a infraestrutura e os dados.
- Arquitetura modular e extensível.
- Suporte multiplataforma.
- Redução dos custos de infraestrutura.
- Distribuição automatizada de aplicações versionadas e assinadas.

## Estado do projeto

🚧 Em desenvolvimento — Fase inicial.

As funcionalidades e tecnologias apresentadas correspondem à arquitetura e aos objetivos previstos, podendo evoluir durante o desenvolvimento.

---

**VCCChat — Private. Secure. Connected.**

## Version 0.0.4

Private and group conversations, REST messaging,
cursor pagination, delivery and read receipts,
and soft message deletion.

See [API documentation](docs/API-v0.0.4.md)
and [Changelog](CHANGELOG.md).
