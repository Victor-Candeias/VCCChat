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
- Independent asynchronous HTTP REST client using HTTPX.
- Asynchronous REST client lifecycle management.
- HTTP GET and POST operations.
- Bearer access token support.
- Configurable connection and request timeouts.
- Structured HTTP, timeout, transport and protocol errors.
- Retry-After response header support.
- Injectable HTTP transport for automated testing.
- Desktop client core architecture for Windows and Linux.
- Asynchronous AuthClient authentication service.
- Immutable SessionTokens, AuthenticatedUser and AuthSession models.
- REST login and logout operations.
- Authenticated identity verification through the users/me endpoint.
- Monotonic access token expiration tracking.
- Optional authenticated local SQLite account binding.
- Local account and checkpoint preservation after relogin.
- Serialized authentication lifecycle operations.
- Best-effort remote session cleanup after failed authentication.
- Real REST authentication integration tests.
- REST synchronization response models and validation.
- Opaque server checkpoint retrieval.
- Complete conversation and message pagination.
- Message delivery, read status and tombstone recovery.
- FullSnapshot model for complete synchronization data.
- SyncClient full snapshot collection.
- SyncEngine authenticated initial synchronization.
- Atomic persistence of snapshots, cursors and revisions.
- Initial synchronization concurrency and cancellation tests.
- Eight real server synchronization integration tests.
- Initial synchronization technical documentation.

### Security

- Domain-separated cursor encryption key.
- Authenticated cursor encryption.
- User-bound cursor validation.
- Rejection of legacy and malformed cursors.
- Cursor invalidation after JWT secret rotation.
- Protection against concurrent administrator removal.
- Generic database error responses without SQL details.
- REST endpoint path validation.
- Rejection of external URLs and path traversal.
- Access token validation and header injection protection.
- TLS certificate verification enabled.
- Automatic HTTP redirects disabled.
- Environment proxy configuration disabled.
- Generic REST error messages without response bodies.
- Rejection of malformed JSON and non-object responses.
- In-memory access and refresh token management.
- No intentional client-side persistence of passwords or tokens.
- Sensitive authentication fields excluded from model representations.
- Authenticated identity mismatch rejection.
- Local session cleanup before remote logout.
- Read-only public REST client configuration.
- Authentication isolation across different servers.
- Access and refresh token revocation integration coverage.
- Authenticated session locking during full synchronization.
- Rejection of synchronization requests after session replacement.
- Local account and authentication transport binding validation.
- Access token expiration validation before snapshot persistence.
- Duplicate conversation, message and status ID detection.
- Pagination ordering and continuation cursor validation.
- Snapshot content and synchronization cursors excluded from repr.
- Persistent revision conflict protection during synchronization.

### Fixed

- Concurrent group administration authorization race.
- HTTP connection reset following handled database errors.
- Queued synchronization switching to a replacement session.
- Accidental cursor exposure through SyncCheckpoint repr.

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
- Client REST transport: 36 additional tests passed in 0.67 seconds.
- Complete client suite: 239 tests passed in 23.31 seconds.
- Full isolated collection: 729 tests without errors.
- Full isolated collection time: 3.83 seconds.
- Authentication session models: 25 additional tests passed.
- AuthClient lifecycle: 13 additional tests passed.
- Local account binding: 7 additional tests passed.
- Authentication robustness: 8 additional tests passed.
- Real REST authentication integration: 10 additional tests passed in 23.16 seconds.
- REST configuration and server isolation: 3 additional tests passed.
- Total authentication and security additions: 66 tests.
- REST and authentication regression: 92 tests passed.
- SQLite storage regression: 108 tests passed.
- Complete client regression: 305 tests passed in 47.99 seconds.
- Full isolated collection: 795 tests without errors.
- Full isolated collection time: 3.91 seconds.
- Full 795-test regression pending.
- Regression date: 2026-12-09.
- Test execution time: 1509.77 seconds.
- SQLite integrity check passed.
- Git diff check passed.
- Production v0.0.4.1 remained healthy.

### Deferred

- Complete client synchronization engine.
- REST synchronization engine integration against the isolated server.
- Automatic JWT refresh and reconnection.
- Platform-specific secure credential persistence.
- Local cache encryption and graphical interface access control.
- Desktop graphical interface using PySide6 (Qt).
- Client reconnection integration tests.
- Additional security and privacy review.
- Concurrency and performance evaluation.
- Multiple-worker architecture.
- Android client integration.
- Cloudflare Tunnel.

### Tests

- Initial synchronization: 209 additional client tests.
- Real synchronization integration: 8 tests passed.
- Complete SQLite storage regression: 108 tests passed.
- REST, authentication and synchronization regression: 293 tests passed.
- Complete client regression: 514 tests passed in 101.20 seconds.
- Global collection: 1004 tests collected in 4.15 seconds.
- SQLite integrity checks passed.
- Production service remained active and unchanged.
- Complete global regression remains pending.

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
