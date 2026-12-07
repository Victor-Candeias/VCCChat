# Changelog

## [0.0.4] - 2026-12-07

### Added

- Alembic database migrations.
- Private and group conversations.
- Conversation membership management.
- REST API for text messages.
- Message history with cursor-based pagination.
- Message idempotency using client_message_id.
- Individual delivery and read receipts.
- Soft deletion of messages.
- Isolated automated testing environment.
- 79 automated functional and robustness tests.
- Server restart persistence test.

### Fixed

- Duplicate authentication and user routers.
- SQLite database files tracked by Git.

### Technical

- SQLite WAL mode.
- Asynchronous SQLAlchemy persistence.
- Configurable database path.
- UTC message timestamps.
- Concurrent message and acknowledgement handling.

### Deferred

- WebSocket communication (v0.0.5).
- File and multimedia uploads.
- Cloudflare Tunnel integration.

