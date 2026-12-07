# VCCChat API v0.0.4

## Infrastructure

- FastAPI
- Uvicorn
- SQLite
- SQLAlchemy Async
- Alembic
- JWT Authentication
- Argon2id

## Production

- Port: 8000
- Workers: 1
- Service: vccchat.service

## Authentication

| Method | Endpoint |
|---|---|
| POST | /api/v1/auth/register |
| POST | /api/v1/auth/login |
| POST | /api/v1/auth/refresh |
| POST | /api/v1/auth/logout |

## Users

| Method | Endpoint |
|---|---|
| GET | /api/v1/users |
| GET | /api/v1/users/me |
| PUT | /api/v1/users/me |

## Conversations

| Method | Endpoint |
|---|---|
| POST | /api/v1/conversations |
| GET | /api/v1/conversations |
| GET | /api/v1/conversations/{conversation_id} |
| GET | /api/v1/conversations/{conversation_id}/members |
| POST | /api/v1/conversations/{conversation_id}/members |
| DELETE | /api/v1/conversations/{conversation_id}/members/{user_id} |

## Messages

| Method | Endpoint |
|---|---|
| POST | /api/v1/conversations/{conversation_id}/messages |
| GET | /api/v1/conversations/{conversation_id}/messages |
| GET | /api/v1/messages/{message_id} |
| POST | /api/v1/messages/{message_id}/delivered |
| POST | /api/v1/messages/{message_id}/read |
| GET | /api/v1/messages/{message_id}/status |
| DELETE | /api/v1/messages/{message_id} |

## Message rules

- Text messages only.
- Maximum content length: 10000 characters.
- Client message identifiers must be UUIDs.
- Message identifiers are unique per sender.
- Pagination defaults to 50 messages.
- Maximum page size: 100 messages.
- Messages are ordered newest first.
- Deleted messages remain in history.
- Deleted message content is hidden by the API.
- Delivery and read status are tracked per recipient.

## Database migration

Current revision: a044cea9f68d

## Automated tests

Run all tests:

    ./scripts/run_tests.sh

Run restart persistence test:

    python scripts/test_restart_persistence.py

## Roadmap

WebSocket support is planned for v0.0.5.
Cloudflare Tunnel integration is deferred.
