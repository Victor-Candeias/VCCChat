# Changelog

## [0.0.5.1]

### Fixed

- Report the server version as `0.0.5.1` in `/api/v1/server/info`, the root response, and the OpenAPI metadata. The server previously reported `0.0.4.1` in the v0.0.5 release.

## v0.0.5 - SEC-001 security correction

- Bind V3 cursors to persistent history generations.
- Reject cursors from previous generations.
- Preserve the 71-character opaque cursor format.
- Add Alembic revision d71b9e204acf.
- Add bounded automatic cursor recovery.
- Replace cache and checkpoints atomically.
- Prevent premature ONLINE status.
- Integrate RESYNC_REQUIRED failure handling.
- Add offline restore generation rotation.
- SEC-001 technically approved after 187 targeted checks and 68 new permanent tests passed.
- Final corrected release regressions: 527 Server tests and 1,577 Client tests passed (2,104 total), with no failures, errors, or skips.
- Migration and backup/rollback rehearsals passed on synthetic SQLite databases.
- Production deployment remains pending.

See [SEC-001](docs/SEC-001-v0.0.5.md).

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
- At this historical milestone, the full 795-test regression was pending.
- Regression date: 2026-12-09.
- Test execution time: 1509.77 seconds.
- SQLite integrity check passed.
- Git diff check passed.
- Production v0.0.4.1 remained healthy.

### Deferred

- Client WebSocket transport and heartbeat.
- Automatic synchronization orchestration and reconnection.
- Automatic recovery from invalid or expired feed cursors.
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
- Complete global regression remained pending at the initial synchronization milestone.

### Incremental client synchronization

Implemented and validated on 2026-12-10.

- Validated models for all seven persistent synchronization event types.
- Authenticated retrieval of paginated incremental changes.
- Opaque cursor validation and bounded page recovery.
- Deduplication of affected conversation identifiers.
- Authorized conversation and message snapshot reconciliation.
- Selective local cache replacement and removal.
- Atomic persistence of each incremental page and its checkpoint.
- Durable recovery following partial synchronization failures.
- Exact cursor cycle detection and configurable page limits.
- Serialized synchronization within an authenticated session.
- Persistent revision conflict protection across independent engines.
- Session replacement, logout and token expiration protection.
- Cancellation and transaction rollback coverage.
- Account and server isolation within shared SQLite storage.
- Sensitive incremental model fields excluded from repr.
- Delivery, read and soft-delete synchronization.
- Membership removal and readmission reconciliation.
- Checkpoint persistence across logout and subsequent login.
- No direct dependencies on server internals or graphical libraries.

### Incremental synchronization validation

- Incremental event models: 110 additional tests.
- Incremental feed retrieval: 34 additional tests.
- Affected conversation identification: 15 additional tests.
- Conversation reconciliation: 72 additional tests.
- Atomic incremental persistence: 14 additional tests.
- Incremental synchronization engine: 18 additional tests.
- Concurrency, security and recovery: 29 additional tests.
- Real incremental synchronization integration: 14 additional tests.
- Incremental unit regression: 292 tests passed in 30.54 seconds.
- Real incremental integration: 14 tests passed in 112.19 seconds.
- Total incremental synchronization additions: 306 tests.
- Complete client regression: 820 tests passed in 241.88 seconds.
- Global collection: 1310 tests collected in 4.76 seconds.
- Global collection includes 490 server tests and 820 client tests.
- Client and test database integrity checks passed.
- Dependency and architecture validation passed.
- Alembic head remains c62a4f901bde.
- Production v0.0.4.1 remained active and healthy.
- At this historical milestone, complete global execution remained pending until point 68.

### Incremental synchronization limitations

- Incremental synchronization is invoked explicitly by the caller.
- WebSocket integration and automatic reconnection are not implemented.
- Automatic JWT refresh and cursor recovery remain deferred.
- REST snapshot collection is not a single server-side transaction.
- Local cache encryption and application-level access control remain deferred.
- Exact cursor cycle detection cannot establish semantic cursor progression.
- Performance and memory limits require further evaluation.

### Python Reference Client - Phase 6.3

#### Added

- Independent asynchronous Python reference client.
- WebSocket transport and typed WebSocket models.
- WebSocket authentication.
- Real-time event processing.
- WebSocket heartbeat and connection supervision.
- Reconnection policy and recovery handling.
- Synchronization coordinator.
- Initial and incremental synchronization coordination.
- ClientEngine lifecycle orchestration.
- Authentication and session lifecycle integration.
- Session expiration handling.
- Controlled resource cleanup and shutdown.
- ClientEngine unit and integration test coverage.

#### Architecture

- Independent client runtime without Server imports.
- Local SQLite persistence and account isolation.
- REST and WebSocket communication interfaces.
- Reusable client core for future desktop interfaces.
- No GUI framework required at runtime.
- No test framework required at runtime.

#### Runtime dependencies

Direct dependencies validated with Python 3.13.5:

- aiosqlite 0.22.1.
- httpx 0.29.0.
- websockets 17.4.

The validated runtime dependency closure contains
3 direct and 6 transitive dependencies.

#### Validation

- Server regression: 490 tests passed.
- Client regression: 1546 tests passed.
- Full project regression: 2036 tests passed.
- Failures: 0.
- Errors: 0.
- Skips: 0.
- Full regression duration: 2000.92 seconds.
- Public interface regression: 176 tests passed.
- Independent Python environment: validated.
- Independent package consistency: validated.
- Client module imports: 15 modules validated.
- Client CLI: validated.
- SQLite persistence and integrity: validated.
- REST lifecycle: validated.
- WebSocket lifecycle: validated.
- Reconnection policy: validated.
- ClientEngine lifecycle: validated.

The public interface regression reused existing tests
and does not increase the total of 2036 tests.

Dependency isolation was verified using previously
validated runtime packages, without system site-packages,
network downloads or new network connections.

#### Documentation

- ClientEngine usage documentation added.
- Public interfaces and lifecycle documented.
- Configuration, authentication and synchronization examples.
- Reconnection and shutdown guidance.
- Future graphical integration guidance.
- Six Python documentation examples checked for syntax.
- [CLIENT-ENGINE-v0.0.5](docs/CLIENT-ENGINE-v0.0.5.md).

#### Phase 6.3 Closure

- Final technical validation completed successfully.
- All 185 repository files audited.
- Python source syntax validated: 154 files.
- Public ClientEngine interfaces validated.
- Documentation examples and links validated.
- Repository integrity verified using SHA-256 manifests.
- Previous full regression: 2036 tests passed.
- Previous public interface regression: 176 tests passed.
- Removed one trailing blank line from Client/websocket.py.
- Python AST and 49 compiled code objects remained identical.
- No new full regression executed for the closure changes.
- Production service and deployment remain unchanged.
- Phase 6.3 implementation and documentation recorded in the closing commit.

#### Deferred

- Native Windows platform validation.
- Desktop graphical user interfaces.
- Android application development.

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
