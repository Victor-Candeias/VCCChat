# Changelog

## [Unreleased] - v0.0.5

### Added

- WebSocket connection manager.
- JWT authentication for WebSocket connections.
- Realtime message creation and deletion events.
- Realtime delivery and read receipts.
- Heartbeat and disconnected-client detection.
- Paginated REST synchronization.
- Persistent incremental synchronization.
- Synchronization checkpoint endpoint.
- Incremental changes endpoint.
- AES-256-GCM encrypted synchronization cursors.
- Persistent global synchronization sequence.
- Automatic synchronization event retention.
- Recovery after cursor expiration.
- Synchronization permission filtering.
- Centralized SQLAlchemy HTTP exception handler.
- Database migration c62a4f901bde.
- Cryptography dependency.
- Persistent synchronization technical documentation.
- Client synchronization and reconnection contract.
- Python reference client package.
- Immutable client configuration.
- Client connection state definitions.
- Initial command-line interface.
- Client-specific dependency requirements.
- Client test URL and database isolation validation.
- Independent asynchronous SQLite client storage.
- Client database application identifier and schema V2.
- Local account and server isolation.
- Persistent conversations, messages and delivery states.
- Opaque synchronization cursor persistence.
- Persistent synchronization revision and ABA protection.
- Atomic full snapshot and incremental page application.
- Transactional cursor invalidation and cache cleanup.
- Concurrent synchronization conflict detection.
- Cancellation and abrupt process termination recovery.

### Security

- Domain-separated cursor encryption key.
- Authenticated cursor encryption.
- User-bound cursor validation.
- Rejection of legacy and malformed cursors.
- Cursor invalidation after JWT secret rotation.
- Protection against concurrent administrator removal.
- Generic database error responses without SQL details.

### Fixed

- Concurrent group administration authorization race.
- HTTP connection reset following handled database errors.

### Changed

- Message and conversation mutations persist sync events.
- Synchronization cursors use the encrypted V2 format.
- Group membership authorization occurs under a write lock.
- Automated tests use isolated database environments.
- HTTP recovery tests exercise persistent connections.

### Validation

- Previous full V1 regression: 463 tests passed.
- V2 cursor, schema and checkpoint regression passed.
- V2 REST synchronization integration regression passed.
- Group authorization regression: 112 tests passed.
- WebSocket transaction atomicity: 7 tests passed.
- HTTP keep-alive recovery: 8 tests passed.
- Database error handling regression: 23 tests passed.
- Full V2 regression: 490 tests passed.
- Reference client configuration and state: 95 tests passed in 0.74 seconds.
- Full isolated test collection: 585 tests collected without errors.
- Full test collection time: 3.67 seconds.
- Client SQLite storage: 108 additional tests passed.
- Atomic synchronization: 18 tests passed.
- Storage recovery: 8 tests passed in 3.95 seconds.
- Complete client suite: 203 tests passed in 23.37 seconds.
- Full isolated collection: 693 tests without errors.
- Full isolated collection time: 3.78 seconds.
- Full 693-test regression pending.
- Regression date: 2026-12-09.
- Test execution time: 1509.77 seconds.
- SQLite integrity check passed.
- Git diff check passed.
- Production v0.0.4.1 remained healthy.

### Deferred

- Python reference client implementation.
- Client reconnection integration tests.
- Additional security and privacy review.
- Concurrency and performance evaluation.
- Multiple-worker architecture.
- Android client integration.
- Cloudflare Tunnel.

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
