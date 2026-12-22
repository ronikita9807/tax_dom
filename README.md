# Firm Payments

A web service that lets an accounting firm pay many other firms in one request: either every
payment is applied, or none is.

## Run

You need Docker. This starts PostgreSQL, applies the migrations, adds the three firms of the brief
and starts the API with two worker processes:

```shell
docker compose up --build
```

Then send the sample request of the brief. The only addition is the `X-API-Key` header:

```shell
curl -i http://localhost:8000/bulk-payments \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: demo-key-pinecrest' \
  -d '{
    "payer_firm_uuid": "3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41",
    "payments": [
      {
        "amount": "6250",
        "payee_firm_uuid": "e5f18b3c-2a9d-4c07-8e6b-1d4a7f9c3b25",
        "description": "Overflow returns, August 2026"
      },
      {
        "amount": "5800.5",
        "payee_firm_uuid": "e5f18b3c-2a9d-4c07-8e6b-1d4a7f9c3b25",
        "description": "Amended returns, August 2026"
      },
      {
        "amount": "1200.75",
        "payee_firm_uuid": "8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10",
        "description": "Bookkeeping cleanup, 3 clients"
      }
    ]
  }'
```

Check the balances:

```shell
docker compose exec db psql -U tax_dom -c 'SELECT name, balance_cents FROM firms ORDER BY id'
```

| Firm | API key |
|---|---|
| Pinecrest CPA Group | `demo-key-pinecrest` |
| Lopez Bookkeeping | `demo-key-lopez` |
| Nair Tax Services | `demo-key-nair` |

- The API documentation is at <http://localhost:8000/docs>.
- If port 8000 is taken: `API_PORT=8080 docker compose up --build`.
- Balances survive a restart. `docker compose down -v` deletes the data and starts afresh.

## Tests

You need [uv](https://docs.astral.sh/uv/), and Docker for the integration tests, which start their
own PostgreSQL:

```shell
uv run pytest tests/unit
uv run pytest tests/integration
```

CI runs both, together with `ruff`, `pyright` and `mypy`, and starts the service with Docker
Compose on every push.

## Approach

The API key is checked first, in a short read-only transaction of its own. Then
`POST /bulk-payments` moves the money in one short database transaction:

1. Validate the body and convert the amounts to integer cents. No transaction is open at this point.
2. Lock the payer and all payees with one `SELECT ... ORDER BY id FOR UPDATE`.
3. Apply the rules to the locked rows: no payment to itself, all firms exist, the balance covers
   the total. If any rule fails, roll back and answer 422.
4. Change the balances, store the payments, commit, and only then answer 201.

| Status | Meaning |
|---|---|
| 201 | All payments are applied |
| 401, 403 | The API key is missing or unknown, or belongs to a firm other than the payer |
| 422 | Denied, nothing was applied; `error_code` gives the reason |
| 503 | The database is busy (nothing was applied) or unavailable (the outcome is unknown) |

The locks live in the database, so this holds for any number of server instances. Two requests
cannot spend the same money, because the second one waits and then reads the new balance. They do
not deadlock either, because every request locks firms in the same order. The price is that
simultaneous payments to one popular firm wait for each other.

**Repeating a request safely.** If a response is lost, the client cannot tell whether the money
moved, and sending the request again would pay twice. With the optional `Idempotency-Key` header a
repeat returns the first result and moves no money. The key is looked up while the payer is
locked, so parallel duplicates are applied once as well. The same key with a different request is
denied, and a denied request does not use up its key. Without the header the service behaves
exactly as the brief describes.

**Why not a conditional update?** `UPDATE ... SET balance = balance - x WHERE balance >= x` also
prevents double spending, and it would be enough if we only debited the payer. But the same
transaction credits the payees, and every `UPDATE` keeps its row locked until the commit. If A pays
B while B pays A, each request would lock its own payer first and then wait for the other one: a
deadlock. We tried it: with three firms paying each other, almost all of 150 parallel requests
failed with deadlocks and lock timeouts, while ordered locks let all of them through. The rows
have to be locked in a common order anyway, and once they are, a plain check is enough.
`CHECK (balance_cents >= 0)` remains as the last line of defence.

The code is split into thin layers: the rules (`domain.py`) are pure functions, the service owns
the transaction, and SQL is isolated in `infra/`. That is a lot of structure for one endpoint, but
the rules can be tested without a database and the locking code can be reviewed in one place.

If you review the code, start with these files in `src/tax_dom/payments/`:

- `service.py`: the transaction and the order of the steps;
- `infra/repository.py`: the locks and the SQL;
- `domain.py`: the rules.

The races are covered by `tests/integration/payments/test_concurrency.py` and
`test_idempotency.py`: two application instances with separate connection pools share one
PostgreSQL.

## Assumptions

- All balances live in our own database, so one database transaction is enough: there are no
  external payment providers to coordinate with.
- The brief does not mention access control. Moving money for anyone who knows a firm's UUID
  felt wrong, so each firm has its own API key (`X-API-Key` header) and can only pay from its own
  balance. The key is checked before the fields of the body. Only a body that is not valid JSON
  gives 422 even without a key, because the framework parses JSON first.
- The brief sets no limit on the number of payments. We accept up to 1000 per request, so that
  a single request cannot hold locks on many firms for long.
- An amount has at most 12 digits before the decimal point, so the total of the largest request
  always fits into `BIGINT`. Ambiguous spellings such as `".5"`, `"5."`, `"007"` or `"1,000"` are
  rejected rather than guessed.
- A description is required, may be empty and has at most 1000 characters.
- A firm cannot pay itself.
- The same payee may appear several times in a request, as in the sample.
- Unknown JSON fields are ignored.
- An idempotency key has 1 to 255 printable ASCII characters and is unique within a firm; anything
  else gives 422. Keys never expire, on purpose: they live with the payments they protect, and an
  expired key would make a late repeat pay twice.
- Repeats are compared by meaning: `"300"` and `"300.00"` are the same amount, while the order of
  the payments matters.

## Differences from the schema in the brief

`firms` and `payments` keep the column names of the brief. On top of that:

- **`BIGINT` for money.** A 32-bit `INTEGER` overflows at about $21.5 million, which is too low
  for the balance of a large practice.
- **`bulk_payments` table.** One row per applied request. It ties the payments of a request
  together and holds the optional idempotency key.
- **`payments.bulk_payment_id` and `payments.position`.** The request a payment belongs to and
  its place in that request.
- **`api_keys` table.** Only a SHA-256 hash of each key is stored.
- **Constraints.** `NOT NULL`, `UNIQUE`, foreign keys and `CHECK`s (for example, a balance is
  never negative) make the database the last line of defence if the code has a bug.

## Issues we ran into

- **A pool that could stall itself.** FastAPI validates a response in the same thread pool that
  runs the handlers, while the database session is still open. Under load, finished requests
  could hold every connection and wait for threads that were themselves waiting for a
  connection. Two rules prevent it: a worker has as many threads as connections, and a
  transaction always ends before the handler returns.
- **A small request with a huge response.** The length limit of `payments` did not stop the
  validation of its items, so 800 KB of invalid items produced 58 MB of error messages. The
  length is now checked first.
- **Two statuses for a malformed body.** The framework answers 400 to some unparsable bodies and
  422 to others. We always answer 422.
- **"Nothing was applied" is not always true.** If the connection drops during `COMMIT`, nobody
  knows whether it succeeded. A 503 therefore says either `database_busy` (rolled back, safe to
  repeat) or `database_unavailable` (outcome unknown).
- **`now()` is the start of the transaction.** A request that waited for a lock was recorded as
  earlier than the payment it had waited for. `created_at` now uses `clock_timestamp()`, taken
  while the firms are locked, so it follows the real order of transfers.
- **A race test that could not fail.** The first test of the lock order stayed green without
  `ORDER BY`, because the sample firms happen to have the same order by id and by UUID. We found
  it by breaking the code on purpose, and then checked the other concurrency tests the same way.

## Possible improvements

- **Store denied requests.** They matter for support and auditing (who tried to pay whom, and
  why it was refused), so they deserve a place in the database and not only in the logs. The
  brief does not ask for it, so we left it out: a denied request rolls back and is only logged.
- Let idempotency keys expire after a documented period, if their number ever becomes a problem.
- Issue, rotate and revoke API keys; add users and roles.
- Keep a double-entry ledger, so that every balance can be derived from its history.
- Give `/health` its own connection. It shares the pool with payments, so when many requests wait
  for one busy firm it may take seconds to answer, and a load balancer with a short timeout could
  drop a working instance.
- Add metrics, tracing, rate limiting and a limit on the size of a request body.

## How AI was used

The only AI tool was **Claude Code**, in two roles:

- **Building.** One long session: discussing the brief, writing `CLAUDE.md` with the agreed
  decisions, then the code, tests and documentation, one branch per stage.
- **Reviewing.** Separate sessions that had not taken part in the design discussion reviewed the
  stages before they were merged. They found real problems: a stalled connection pool, a timeout
  reported as 500, a missing rollback test, and demo keys that could be attached to another firm.

I made the decisions and approved the stages: a synchronous stack, a mandatory API key, the
optional idempotency key, a separate table that links the payments of a request, and leaving out
the storage of denied requests to keep the scope reasonable.

- [`CLAUDE.md`](CLAUDE.md) holds the instructions and decisions the agent worked from (in Russian).
- [`docs/ai-logs/`](docs/ai-logs/) holds the conversations (mostly in Russian). The dialogue is not
  cleaned up or summarised. The only edits: my work email, details of my employer and names of my
  other projects are replaced with `[redacted]`, and the full text of the brief is removed because
  it belongs to TaxDome. Left out are the context that Claude Code adds by itself, such as system reminders and tool lists, and
  the model's internal reasoning notes. The original session files are available on request.

## Two quick questions

**How much time did you spend on this task?** Less than 3h: about two and a half hours, including
the design discussion and the reviews.

**How proud are you of your work?** Fairly proud.
