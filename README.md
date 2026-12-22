# Firm Payments

A web service that lets an accounting firm pay many other firms in one request: either every
payment is applied, or none is.

> Work in progress. The notes below are collected while the service is being built; the
> solution overview and run instructions will follow.
>
> - [x] Application skeleton: settings, connection pool, uniform error responses
> - [x] Database schema and migration
> - [x] Request validation and the rules that accept or deny a request
> - [x] `POST /bulk-payments`: row locks and a single transaction
> - [x] Concurrency tests
> - [x] API keys
> - [x] Idempotency key
> - [ ] Docker Compose, demo data, health check, CI

## Approach

The API key is checked first, in a short read-only transaction of its own. Then
`POST /bulk-payments` moves the money in one short database transaction:

1. Validate the body and convert the amounts to integer cents. No transaction is open at this point.
2. Lock the payer and all payees with one `SELECT ... ORDER BY id FOR UPDATE`.
3. Apply the rules to the locked rows: no payment to itself, all firms exist, the balance covers
   the total. If any rule fails, roll back and answer 422.
4. Change the balances, store the payments, commit, and only then answer 201.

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
have to be locked in a common order anyway, and once they are, a plain check is
enough. `CHECK (balance_cents >= 0)` remains as the last line of defence.

The code is split into thin layers: the rules (`domain.py`) are pure functions, the service owns
the transaction, and SQL is isolated in `infra/`. That is a lot of structure for one endpoint, but
the rules can be tested without a database and the locking code can be reviewed in one place.

## Assumptions

- All balances live in our own database, so one database transaction is enough: there are no
  external payment providers to coordinate with.
- The brief does not mention access control. Moving money for anyone who knows a firm's UUID
  felt wrong, so each firm has its own API key (`X-API-Key` header) and can only pay from its own
  balance. A missing or unknown key gives 401, a key of another firm gives 403.
  The key is checked before the fields of the body, so a stranger learns nothing about the format.
  Only a body that is not valid JSON gives 422 even without a key, because the framework parses
  JSON first.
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
  `ORDER BY`, because the sample firms happen to have the same order by id and by UUID. We now
  check every concurrency test by breaking the code on purpose.

## Possible improvements

- **Store denied requests.** They matter for support and auditing (who tried to pay whom, and
  why it was refused), so they deserve a place in the database and not only in the logs. The
  brief does not ask for it, so we left it out: a denied request rolls back and is only logged.
- Let idempotency keys expire after a documented period, if their number ever becomes a problem.
- Issue, rotate and revoke API keys; add users and roles.
- Keep a double-entry ledger, so that every balance can be derived from its history.
- Add metrics, tracing, rate limiting and a limit on the size of a request body.
