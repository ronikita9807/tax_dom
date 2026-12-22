# Firm Payments

A web service that lets an accounting firm pay many other firms in one request: either every
payment is applied, or none is.

> Work in progress. The notes below are collected while the service is being built; the
> solution overview and run instructions will follow.

## Assumptions

- All balances live in our own database, so one database transaction is enough: there are no
  external payment providers to coordinate with.
- The brief does not mention access control. Moving money for anyone who knows a firm's UUID
  felt wrong, so each firm has its own API key and can only pay from its own balance.
- The brief sets no limit on the number of payments. We accept up to 1000 per request, so that
  a single request cannot hold locks on many firms for long.
- The same payee may appear several times in a request, as in the sample.
- Unknown JSON fields are ignored.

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

## Possible improvements

- **Store denied requests.** They matter for support and auditing (who tried to pay whom, and
  why it was refused), so they deserve a place in the database and not only in the logs. The
  brief does not ask for it, so we left it out: a denied request rolls back and is only logged.
- Issue, rotate and revoke API keys; add users and roles.
- Keep a double-entry ledger, so that every balance can be derived from its history.
- Add metrics, tracing and rate limiting.
