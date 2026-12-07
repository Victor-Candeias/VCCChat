# Changelog

## [0.0.4.1] - 2026-12-07

### Fixed

- Removed duplicate message delivery endpoint.
- Removed duplicate message read endpoint.
- Removed duplicate message status endpoint.
- Eliminated duplicate OpenAPI Operation ID warnings.

### Added

- Regression test for duplicate OpenAPI Operation IDs.
- Regression test for duplicate router endpoints.

### Changed

- Updated application version to 0.0.4.1.
- Updated README with the current server architecture.

### Validation

- 81 automated tests passed before the version update.
- 24 REST API operations validated.
- Restart persistence test passed.
- SQLite integrity check passed.
- Database backup created and validated.
- No pending Alembic migrations.
- No database schema changes.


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

