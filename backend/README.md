# VoltCare AI FastAPI backend

The FastAPI application provides public customer APIs, a protected owner API,
and the PostgreSQL-backed LangGraph customer assistant. It does not replace
the legacy SQLite/CSV workflows. SQLite and CSV records are not read or
migrated here.

## Local setup

Install the requirements in the project's chosen Python environment. Set
`DATABASE_URL`, `APP_ENV=development`, and
`CORS_ALLOWED_ORIGINS=http://localhost:5173` in the process environment or
merge those placeholders into the existing local `.env` without overwriting
its contents. Never commit `.env` or real credentials.

With PostgreSQL running and `DATABASE_URL` targeting a new, empty development
database, run these commands from the project root:

```powershell
python -m alembic upgrade head
python -m backend.provision_owner --email owner@example.com
python -m backend.seed_sample_configuration
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload
```

Owner provisioning prompts for the password twice and stores only an Argon2id
hash. The sample seed command inserts only explicitly marked sample services
and slots and never overwrites rows with matching codes. It skips any sample
slot without an explicit configured end time rather than inventing a duration.
Sample prices and appointment slots must not be presented as confirmed
business configuration.

Interactive API documentation is available at `/docs`; health checks are at
`/api/health` and `/api/public/health`.

## Security and stage boundaries

- Customers do not need accounts. Public responses contain references and
  customer-safe status only.
- `POST /api/public/chat` starts or continues an assistant conversation. A
  newly started conversation returns a UUIDv4 and an unpredictable
  `conversation_token`; retain both and send the token in the
  `X-Conversation-Token` header for every continuation. The token is returned
  only when the conversation is created. A UUID alone does not grant access.
- The server stores only a hash of the conversation capability in its existing
  PostgreSQL LangGraph checkpoint state. No conversation ownership table or
  application-data migration is added for chat.
- The chat intake collects non-contact request details across turns. Customer
  name and contact details are kept out of the persisted draft and must be
  supplied with the turn that completes an enquiry, complaint, or booking
  request.
- Booking proposals remain pending until an authenticated owner decides them.
  The existing transactional approval API and outbox worker resume the same
  conversation. A conversation supports one booking proposal; start a new
  conversation for another booking request.
- No FAQ or policy knowledge source is configured yet, so the FAQ specialist
  reports that verified information is unavailable rather than inventing it.
- Owner endpoints require the server-side session cookie and backend auth
  checks. Mutating owner requests also require the CSRF cookie and
  `X-CSRF-Token` header.
- Request tracking returns `503` until a real delivery provider is configured.
- The rate limiter is process-local; run one API worker for this MVP or add a
  shared limiter before scaling to multiple workers.

## Tests

Set `VOLTCARE_TEST_DATABASE_URL` to a disposable PostgreSQL test database named
`voltcare_stage1_test_<suffix>`, then run:

```powershell
python -m unittest discover -s tests
```

Tests create and drop uniquely named schemas inside that isolated database.
