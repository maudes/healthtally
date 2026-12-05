# Phase 2 development plan

Status: all steps built; remaining work is review and polishing. Progress (Step 0 and Phase A done, Phase B done (steps 5-7), Phase C done (steps 8-9), Phase D done (JSON and FHIR export/import)). Scope is the two Phase 2 workstreams in the README: the local-first revamp, and import/export with FHIR.

## Decisions

| Topic | Decision |
|---|---|
| User settings file | `data/healthtally.config.json`, git-ignored. A committed `config.example.json` shows the shape, like `.env.example`. |
| LocalKV backend | SQLite, in its own file (`data/localkv.db`), separate from the main database so token store and data storage stay independent options. |
| Order | Fill the empty tests first, then build. |
| Dev and prod Redis | Currently share one Upstash database and token. Split them before real users exist. |

### What the settings file is for

It records the choices a user makes in the setup wizard and settings page. It holds no secrets: no passphrase, no encryption key, no token. The salt and KDF parameters are stored because unlocking needs them, and they are not secret.

It is a file, not a database table, because the app must know which database to open before it can open one.

Secrets stay in `.env.<ENV>` (SMTP password, Redis token, `SECRET_KEY`). The settings file only holds options.

See [`config.example.json`](../config.example.json).

## Current state (what the plan builds on)

- Token and OTP code only use five Redis methods: `set`, `setex`, `get`, `delete`, `scan`. The client is passed in as a parameter (`services/jwt_token.py`, `services/redis_otp.py`), so a second backend can slot in.
- The Redis client is created in one place (`redis_client.py`) and the DB engine in another (`db.py`).
- Settings are read once at startup from `.env.<ENV>` (`config/settings.py`).
- `tests/test_auth.py`, `test_profile.py` and `test_record.py` are empty, so login, profile and daily records have no tests.

## Steps

Each step is its own commit. Each phase (A to D) is its own PR. Phase 1 behaviour must stay unchanged unless a settings file says otherwise.

### Step 0: Fill the empty tests

- Add tests for auth (register, login, verify, logout, token refresh), profile and daily record.
- Replace the real Redis with an in-memory fake in these tests, so they run offline and later work unchanged against LocalKV.
- Keep the existing `auth_client` fixture for authenticated routes.

### Phase A: Foundation

1. **Config service.** Read and write `data/healthtally.config.json`. No file means Phase 1 behaviour. Add `data/` to `.gitignore`.
2. **Token store abstraction.** A small interface with the five methods above. Wrap Upstash Redis as the first implementation. `get_redis_client()` picks the backend from the settings file.
3. **LocalKV.** Second implementation on SQLite: expiry timestamp column, `scan` via pattern match. Shorter token lifetime in local modes.
4. **Data engine selection.** `db.py` builds PostgreSQL or SQLite from the settings. Then add SQLCipher for the encrypted option. SQLCipher: the `sqlcipher3` package ships prebuilt macOS wheels, so no compiling or brew is needed; it is an optional extra (`uv sync --extra encrypted`).
   Also run `alembic upgrade head` at startup for local databases, after copying the database file to a backup, so users never have to run migrations by hand.

### Phase B: Login and security

5. **Passphrase login.** Argon2id key derivation, recovery key, attempt limits with backoff, idle auto-lock. Built with key wrapping: one random data key, stored encrypted under the passphrase and under the recovery key, so changing the passphrase never re-encrypts the database. Still open: shorter token lifetime in local modes.
6. **Email OTP step-up.** (Done: tiers in `services/stepup.py`, `/api/stepup`, `require_stepup(action)` dependency for export/import to use, applied to change email.) Apply the verification tiers from the README (export, import, switch storage, change email). Settle the OTP defaults here: 5 minutes valid, 3 attempts, then a 30 minute lock.
7. **Encryption bound to the passphrase.** With encryption on, Email OTP cannot replace the passphrase. (Done: OTP login routes refuse when email OTP is off or data is encrypted; encryption requires passphrase login; the dashboard still has no passphrase login page, which comes with Phase C.)

### Phase C: Interface

8. **Setup wizard.** (Done: `/api/setup`, one-time code printed in the server console, `dashboard/pages/setup.py`, passphrase login on the dashboard login page. Presets: local_vault = passphrase + encrypted SQLite + LocalKV; cloud = Phase 1; hybrid = both logins + plain SQLite + LocalKV; advanced = pick each.) Localhost only, one-time code, closes after use. Presets: Local vault, Cloud connected, Hybrid, Advanced.
9. **Settings page.** (Done: `/api/settings` and `dashboard/pages/settings.py` for login methods, first passphrase, token store; change passphrase and change email reuse the existing endpoints. Owner only. Switching data storage moves rows between databases, so it ships with Phase D as export then import, not as a separate copy tool.) Change login, passphrase, email, token store, data storage. Entry points for export and import.

### Phase D: FHIR (can run in parallel after step 4)

10. **JSON export/import, then FHIR Bundle.** (JSON done: `/api/exchange/export/json` and `/import/json`, both behind step-up; import checks the whole file first, writes all or nothing, skips or overwrites days that already exist, applies profile and goal only when asked. FHIR Bundle done: `/api/exchange/export/fhir` and `/import/fhir`, R4B via `fhir.resources`, codes in `services/fhir_codes.py` with their sources; import only reads vitals, never touches the daily log.) Observation resources for blood pressure, heart rate, temperature, SpO2 and glucose, with codes checked against the official tables, using `fhir.resources`. Export and import go through the step 6 verification.

## Throughout

- Write tests with each step, not at the end.
- Update the Phase 2 markers in the README as items land.
- Candidate libraries (`argon2-cffi`, `sqlcipher3`, `fhir.resources`) are confirmed when each step starts.
