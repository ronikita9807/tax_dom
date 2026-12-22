# Review session `9c1f97b5-adb1-4b16-93f7-60764813b61d`

Times are in UTC.

## User · 20:53:29

<command-name>/clear</command-name>
            <command-message>clear</command-message>
            <command-args></command-args>

## User · 20:53:50

Проведи ревью ветки feat/idempotency-key относительно main по правилам из CLAUDE.md.

### Tool call: Bash · Show branch commits and source diff · 20:53:51

```shell
git log --oneline main..HEAD; git diff --stat main...HEAD; git diff main...HEAD -- src migrations README.md CLAUDE.md pyproject.toml
```

### Tool call: Bash · Show test diff · 20:53:52

```shell
git diff main...HEAD -- tests
```

### Tool call: Bash · Read full source and migrations · 20:53:53

```shell
cd src/tax_dom && cat payments/service.py payments/api.py payments/domain.py payments/commands.py payments/ports.py payments/infra/*.py payments/dependencies.py payments/dto.py payments/money.py shared/error_handlers.py shared/exceptions.py shared/dependencies.py shared/db.py auth/dependencies.py main.py; cat ../../migrations/versions/*.py
```

### Tool call: Bash · Run linters, type checks and tests · 20:53:54

```shell
uv run ruff check . ; uv run ruff format --check . ; uv run pyright | tail -5; uv run mypy | tail -5; uv run pytest -q 2>&1 | tail -15; git status --short
```

<details><summary>Tool result</summary>

```
<persisted-output>
Output too large (43.8KB). Full output saved to: /Users/nikitarozkov/.claude/projects/-Users-nikitarozkov-PycharmProjects-tax-dom/9c1f97b5-adb1-4b16-93f7-60764813b61d/tool-results/biy459uu2.txt

Preview (first 2KB):
import logging
from uuid import UUID

from tax_dom.payments.commands import CreateBulkPaymentCommand
from tax_dom.payments.domain import BulkPayment, Idempotency, hash_request, replay, settle
from tax_dom.payments.dto import BulkPaymentDTO
from tax_dom.payments.money import format_amount
from tax_dom.payments.ports import PaymentsRepository, TransactionManager
from tax_dom.shared.exceptions import PermissionDeniedError, RequestDeniedError

logger = logging.getLogger(__name__)


class BulkPaymentsService:
    def __init__(self, repository: PaymentsRepository, transactions: TransactionManager) -> None:
        self._repository = repository
        self._transactions = transactions

    def create(
        self,
        command: CreateBulkPaymentCommand,
        *,
        caller_firm_uuid: UUID,
        idempotency_key: str | None = None,
    ) -> BulkPaymentDTO:
        """Apply all payments in one transaction.

        Raise ``PermissionDeniedError`` if the caller is not the payer and ``RequestDeniedError``
        if the request breaks a payment rule. A repeat with the same idempotency key returns the
        result of the first request and moves no money.
        """
        outcome = "failed"
        try:
            if caller_firm_uuid != command.payer_firm_uuid:
                raise PermissionDeniedError(
                    error_code="payer_is_not_caller",
                    message="A firm can only pay from its own balance.",
                )
            idempotency = (
                Idempotency(idempotency_key, hash_request(command)) if idempotency_key else None
            )
            with self._transactions.begin():
                bulk_payment, is_repeated = self._apply_once(command, idempotency)
            # Set after the block: only now is the transaction committed.
            outcome = f"{'repeated' if is_repeated else 'applied'} id={bulk_payment.id}"
        except RequestDeniedError as error:
...
</persisted-output>
```

</details>

<details><summary>Tool result</summary>

```
diff --git a/tests/payments/fakes.py b/tests/payments/fakes.py
index f18edd0..4aceaf8 100644
--- a/tests/payments/fakes.py
+++ b/tests/payments/fakes.py
@@ -4,7 +4,14 @@ from datetime import UTC, datetime
 from uuid import UUID
 
 from tax_dom.payments.commands import CreateBulkPaymentCommand
-from tax_dom.payments.domain import BulkPayment, Firm, Payment, Settlement
+from tax_dom.payments.domain import (
+    AppliedRequest,
+    BulkPayment,
+    Firm,
+    Idempotency,
+    Payment,
+    Settlement,
+)
 
 
 class FakeTransactionManager:
@@ -27,15 +34,25 @@ class FakePaymentsRepository:
         self._firms = firms
         self._transactions = transactions
         self.applied: list[Settlement] = []
+        self._by_key: dict[tuple[UUID, str], AppliedRequest] = {}
 
     def lock_firms(self, uuids: Collection[UUID]) -> list[Firm]:
         assert self._transactions.outcome == "active", "locks need an open transaction"
         return [firm for firm in self._firms if firm.uuid in uuids]
 
-    def apply(self, command: CreateBulkPaymentCommand, settlement: Settlement) -> BulkPayment:
+    def find_applied(self, payer_uuid: UUID, idempotency_key: str) -> AppliedRequest | None:
+        assert self._transactions.outcome == "active", "the payer must be locked"
+        return self._by_key.get((payer_uuid, idempotency_key))
+
+    def apply(
+        self,
+        command: CreateBulkPaymentCommand,
+        settlement: Settlement,
+        idempotency: Idempotency | None,
+    ) -> BulkPayment:
         assert self._transactions.outcome == "active", "writes need an open transaction"
         self.applied.append(settlement)
-        return BulkPayment(
+        bulk_payment = BulkPayment(
             id=len(self.applied),
             created_at=datetime(2026, 8, 31, tzinfo=UTC),
             payer_firm_uuid=command.payer_firm_uuid,
@@ -45,3 +62,8 @@ class FakePaymentsRepository:
                 for position, p in enumerate(command.payments, start=1)
             ),
         )
+        if idempotency is not None:
+            self._by_key[command.payer_firm_uuid, idempotency.key] = AppliedRequest(
+                idempotency.request_hash, bulk_payment
+            )
+        return bulk_payment
diff --git a/tests/payments/sample.py b/tests/payments/sample.py
index 0c79ebe..87101a0 100644
--- a/tests/payments/sample.py
+++ b/tests/payments/sample.py
@@ -31,7 +31,9 @@ SAMPLE_REQUEST = bulk_payment(
 )
 
 
-def pay(client: TestClient, request: dict[str, Any]) -> Response:
+def pay(client: TestClient, request: dict[str, Any], key: str | None = None) -> Response:
     """Send the request with the API key of its payer."""
     headers = {"X-API-Key": API_KEYS[request["payer_firm_uuid"]]}
+    if key is not None:
+        headers["Idempotency-Key"] = key
     return client.post("/bulk-payments", json=request, headers=headers)
diff --git a/tests/payments/test_idempotency.py b/tests/payments/test_idempotency.py
new file mode 100644
index 0000000..89bc17f
--- /dev/null
+++ b/tests/payments/test_idempotency.py
@@ -0,0 +1,149 @@
+from concurrent.futures import ThreadPoolExecutor
+from typing import Any
+
+import pytest
+from fastapi.testclient import TestClient
+from sqlalchemy import Engine, text
+
+from tax_dom.main import create_app
+from tax_dom.payments.commands import CreateBulkPaymentCommand
+from tax_dom.payments.domain import hash_request
+from tax_dom.shared.settings import Settings
+from tests.payments.database import count_rows, read_balances, wait_for_blocked_queries
+from tests.payments.sample import (
+    BALANCES,
+    LOPEZ,
+    NAIR,
+    PINECREST,
+    bulk_payment,
+    pay,
+    payment,
+)
+
+# Spends the whole balance: a repeat that is not recognised is denied.
+WHOLE_BALANCE = bulk_payment(LOPEZ, payment(NAIR, "300", "a"), payment(PINECREST, "200", "b"))
+
+
+def test_repeat_returns_first_result_and_moves_no_money(client: TestClient, db: Engine) -> None:
+    first = pay(client, WHOLE_BALANCE, key="key-1")
+    balances = read_balances(db)
+
+    second = pay(client, WHOLE_BALANCE, key="key-1")
+
+    assert first.status_code == second.status_code == 201
+    assert second.json() == first.json()
+    assert read_balances(db) == balances
+    assert count_rows(db, "bulk_payments") == 1
+
+
+def test_key_reused_for_different_request_is_denied(client: TestClient, db: Engine) -> None:
+    pay(client, bulk_payment(LOPEZ, payment(NAIR, "1")), key="key-1")
+    balances = read_balances(db)
+
+    response = pay(client, bulk_payment(LOPEZ, payment(NAIR, "2")), key="key-1")
+
+    assert response.status_code == 422
+    assert response.json()["error_code"] == "idempotency_key_reused"
+    assert read_balances(db) == balances
+
+
+def test_denied_request_does_not_use_up_its_key(client: TestClient, db: Engine) -> None:
+    request = bulk_payment(LOPEZ, payment(NAIR, "600"))
+    denied = pay(client, request, key="key-1")
+    with db.begin() as connection:
+        connection.execute(
+            text("UPDATE firms SET balance_cents = 60000 WHERE uuid = :uuid"), {"uuid": LOPEZ}
+        )
+
+    accepted = pay(client, request, key="key-1")
+
+    assert denied.status_code == 422
+    assert accepted.status_code == 201
+    assert read_balances(db)[LOPEZ] == 0
+
+
+def test_firms_can_use_the_same_key(client: TestClient, db: Engine) -> None:
+    responses = [
+        pay(client, bulk_payment(LOPEZ, payment(NAIR, "1")), key="key-1"),
+        pay(client, bulk_payment(NAIR, payment(LOPEZ, "1")), key="key-1"),
+    ]
+
+    assert [response.status_code for response in responses] == [201, 201]
+    assert count_rows(db, "bulk_payments") == 2
+
+
+def test_requests_without_key_are_applied_every_time(client: TestClient, db: Engine) -> None:
+    request = bulk_payment(LOPEZ, payment(NAIR, "1"))
+
+    pay(client, request)
+    pay(client, request)
+
+    assert read_balances(db)[LOPEZ] == BALANCES[LOPEZ] - 200
+
+
+@pytest.mark.parametrize("key", ["", "k" * 256, "tab\tinside"])
+def test_invalid_key_is_rejected(client: TestClient, db: Engine, key: str) -> None:
+    response = pay(client, WHOLE_BALANCE, key=key)
+
+    assert response.status_code == 422
+    assert response.json()["error_code"] == "invalid_request"
+    assert read_balances(db) == BALANCES
+
+
+def test_longest_key_is_accepted(client: TestClient) -> None:
+    assert pay(client, WHOLE_BALANCE, key="k" * 255).status_code == 201
+
+
+def test_parallel_duplicates_are_applied_once(settings: Settings, db: Engine) -> None:
+    with (
+        TestClient(create_app(settings)) as first,
+        TestClient(create_app(settings)) as second,
+        ThreadPoolExecutor(10) as executor,
+    ):
+        with db.begin() as gate:
+            gate.execute(text("SELECT id FROM firms FOR UPDATE"))
+            futures = [
+                executor.submit(pay, (first, second)[i % 2], WHOLE_BALANCE, "key-1")
+                for i in range(10)
+            ]
+            wait_for_blocked_queries(db, 10)
+        responses = [future.result() for future in futures]
+
+    assert {response.status_code for response in responses} == {201}
+    assert len({response.text for response in responses}) == 1
+    assert read_balances(db)[LOPEZ] == 0
+    assert count_rows(db, "payments") == 2
+
+
+def _hash(request: dict[str, Any]) -> str:
+    return hash_request(CreateBulkPaymentCommand.model_validate(request))
+
+
+def test_request_hash_ignores_spelling() -> None:
+    respelled = bulk_payment(
+        LOPEZ.upper(), payment(NAIR, "300.00", "a"), payment(PINECREST, "200.0", "b")
+    )
+
+    assert _hash(respelled | {"note": "ignored"}) == _hash(WHOLE_BALANCE)
+
+
+@pytest.mark.parametrize(
+    "other",
+    [
+        bulk_payment(NAIR, payment(LOPEZ, "300", "a"), payment(PINECREST, "200", "b")),
+        bulk_payment(LOPEZ, payment(NAIR, "300.01", "a"), payment(PINECREST, "200", "b")),
+        bulk_payment(LOPEZ, payment(NAIR, "300", "A"), payment(PINECREST, "200", "b")),
+        bulk_payment(LOPEZ, payment(PINECREST, "200", "b"), payment(NAIR, "300", "a")),
+        bulk_payment(LOPEZ, payment(NAIR, "300", "a")),
+    ],
+    ids=["payer", "amount", "description", "order", "count"],
+)
+def test_request_hash_depends_on_every_field(other: dict[str, Any]) -> None:
+    assert _hash(other) != _hash(WHOLE_BALANCE)
+
+
+def test_request_hash_format_is_stable() -> None:
+    """Hashes are stored: if this fails, keys of earlier requests stop working."""
+    assert _hash(WHOLE_BALANCE) == (
+        "58f5a7097b116ce1755e7c9da058c5c07180e34d7e239791f5ca763a8d5c5d79"
+    )
diff --git a/tests/payments/test_service.py b/tests/payments/test_service.py
index 9fd76d3..5a68843 100644
--- a/tests/payments/test_service.py
+++ b/tests/payments/test_service.py
@@ -81,3 +81,18 @@ def test_payment_from_another_firm_is_denied_before_locking(
         f"bulk payment denied error_code=payer_is_not_caller caller={NAIR} "
         f"payer={LOPEZ} payments=1 total=1.00"
     ]
+
+
+def test_repeated_request_is_logged_as_repeated(caplog: pytest.LogCaptureFixture) -> None:
+    transactions = FakeTransactionManager()
+    repository = FakePaymentsRepository(FIRMS, transactions)
+    service = BulkPaymentsService(repository, transactions)
+    command = CreateBulkPaymentCommand.model_validate(bulk_payment(LOPEZ, payment(NAIR, "1")))
+    first = service.create(command, caller_firm_uuid=UUID(LOPEZ), idempotency_key="key")
+
+    with caplog.at_level(logging.INFO):
+        second = service.create(command, caller_firm_uuid=UUID(LOPEZ), idempotency_key="key")
+
+    assert second == first
+    assert len(repository.applied) == 1
+    assert caplog.messages == [f"bulk payment repeated id=1 payer={LOPEZ} payments=1 total=1.00"]
```

</details>

<details><summary>Tool result</summary>

```
43ddf49 docs: describe the idempotency key
ace190f feat: make repeated requests safe with an idempotency key
 CLAUDE.md                                |   8 +-
 README.md                                |   9 +-
 src/tax_dom/payments/api.py              |  26 +++++-
 src/tax_dom/payments/domain.py           |  41 +++++++++
 src/tax_dom/payments/infra/repository.py |  64 ++++++++++++-
 src/tax_dom/payments/ports.py            |  22 ++++-
 src/tax_dom/payments/service.py          |  36 ++++++--
 src/tax_dom/shared/error_handlers.py     |   3 +-
 tests/payments/fakes.py                  |  28 +++++-
 tests/payments/sample.py                 |   4 +-
 tests/payments/test_idempotency.py       | 149 +++++++++++++++++++++++++++++++
 tests/payments/test_service.py           |  15 ++++
 12 files changed, 380 insertions(+), 25 deletions(-)
diff --git a/CLAUDE.md b/CLAUDE.md
index c41b743..36db58f 100644
--- a/CLAUDE.md
+++ b/CLAUDE.md
@@ -85,6 +85,10 @@ Python 3.14, `uv`, src-layout (`src/tax_dom/`). Модульная гексаг
   платежей значим.
 - Ключ: 1–255 печатных ASCII-символов, иначе 422. Действует бессрочно.
 - Отказ ключ не занимает: после пополнения баланса повтор может пройти.
+- Ключ проверяем **до** `settle()`: первый запрос мог потратить деньги, и повтор получил бы
+  ложный отказ.
+- Формат `hash_request()` не менять: хеши хранятся в БД, и старые ключи перестанут
+  узнаваться. Эталон закреплён тестом.
 
 ### Валидация входа
 - `amount` — **только строка**: 1–12 ASCII-цифр без ведущих нулей и необязательные 1–2
@@ -184,8 +188,8 @@ SQLAlchemy: вторая повторяет весь SQL.
 | 4 | Разбор запроса и правила `settle()` | `feat/payment-domain-rules` | готово |
 | 5 | `POST /bulk-payments`: блокировки, транзакция, 201/422/503, лог исхода | `feat/bulk-payment-endpoint` | готово |
 | 6 | Тесты конкуренции | `test/concurrency` | готово |
-| 7 | API-ключ | `feat/api-key-auth` | на ревью |
-| 8 | Идемпотентность | — | |
+| 7 | API-ключ | `feat/api-key-auth` | готово |
+| 8 | Идемпотентность | `feat/idempotency-key` | на ревью |
 | 9 | `/health`, Docker Compose, сид, GitHub Actions | — | |
 | 10 | README: решение, запуск, проверка | `main` | |
 | 11 | Экспорт AI-логов | `main` | |
diff --git a/README.md b/README.md
index 9a0c4ec..9f932f2 100644
--- a/README.md
+++ b/README.md
@@ -12,7 +12,7 @@ payment is applied, or none is.
 > - [x] `POST /bulk-payments`: row locks and a single transaction
 > - [x] Concurrency tests
 > - [x] API keys
-> - [ ] Idempotency key
+> - [x] Idempotency key
 > - [ ] Docker Compose, demo data, health check, CI
 
 ## Approach
@@ -31,6 +31,13 @@ cannot spend the same money, because the second one waits and then reads the new
 not deadlock either, because every request locks firms in the same order. The price is that
 simultaneous payments to one popular firm wait for each other.
 
+**Repeating a request safely.** If a response is lost, the client cannot tell whether the money
+moved, and sending the request again would pay twice. With the optional `Idempotency-Key` header a
+repeat returns the first result and moves no money. The key is looked up while the payer is
+locked, so parallel duplicates are applied once as well. The same key with a different request is
+denied, and a denied request does not use up its key. Without the header the service behaves
+exactly as the brief describes.
+
 **Why not a conditional update?** `UPDATE ... SET balance = balance - x WHERE balance >= x` also
 prevents double spending, and it would be enough if we only debited the payer. But the same
 transaction credits the payees, and every `UPDATE` keeps its row locked until the commit. If A pays
diff --git a/src/tax_dom/payments/api.py b/src/tax_dom/payments/api.py
index 91295cb..fc02335 100644
--- a/src/tax_dom/payments/api.py
+++ b/src/tax_dom/payments/api.py
@@ -1,6 +1,7 @@
 from http import HTTPStatus
+from typing import Annotated
 
-from fastapi import APIRouter
+from fastapi import APIRouter, Header
 
 from tax_dom.auth.dependencies import CallerFirmUuidDep
 from tax_dom.payments.commands import CreateBulkPaymentCommand
@@ -38,11 +39,24 @@ def create_bulk_payment(
     command: CreateBulkPaymentCommand,
     caller_firm_uuid: CallerFirmUuidDep,
     service: BulkPaymentsServiceDep,
+    idempotency_key: Annotated[
+        str | None,
+        Header(
+            min_length=1,
+            max_length=255,
+            pattern=r"^[\x20-\x7e]+$",
+            description="Makes repeating the request safe. Use a new key for every new payment.",
+        ),
+    ] = None,
 ) -> BulkPaymentDTO:
     """Apply all payments of the request, or none of them.
 
     The `X-API-Key` header must hold a key of the paying firm.
 
+    With an `Idempotency-Key` header the request can be repeated safely, for example when the
+    response was lost: a repeat returns the first result and moves no money. A denied request
+    does not use up its key.
+
     On **201** the money has already moved: the payer is debited and every payee is credited.
 
     On **401** (`invalid_api_key`) the key is missing or unknown; on **403**
@@ -52,9 +66,13 @@ def create_bulk_payment(
     - `invalid_request`: the body is malformed;
     - `self_payment`: the payer is also a payee;
     - `unknown_firm`: `details.firm_uuids` lists the firms that do not exist;
-    - `insufficient_funds`: the balance is below `details.required_amount`.
+    - `insufficient_funds`: the balance is below `details.required_amount`;
+    - `idempotency_key_reused`: the key was already used for a different request.
 
     On **503** with `database_busy` nothing was applied and the request can be repeated; with
-    `database_unavailable` the outcome is unknown.
+    `database_unavailable` the outcome is unknown, and only a repeat with the same
+    `Idempotency-Key` is safe.
     """
-    return service.create(command, caller_firm_uuid=caller_firm_uuid)
+    return service.create(
+        command, caller_firm_uuid=caller_firm_uuid, idempotency_key=idempotency_key
+    )
diff --git a/src/tax_dom/payments/domain.py b/src/tax_dom/payments/domain.py
index 579c9d9..3f31e11 100644
--- a/src/tax_dom/payments/domain.py
+++ b/src/tax_dom/payments/domain.py
@@ -1,10 +1,12 @@
 """Rules that decide whether a bulk payment is applied and how it moves money."""
 
+import json
 from collections import Counter
 from collections.abc import Iterable, Mapping
 from dataclasses import dataclass
 from datetime import datetime
 from enum import StrEnum
+from hashlib import sha256
 from uuid import UUID
 
 from tax_dom.payments.commands import CreateBulkPaymentCommand
@@ -16,6 +18,7 @@ class DenialReason(StrEnum):
     SELF_PAYMENT = "self_payment"
     UNKNOWN_FIRM = "unknown_firm"
     INSUFFICIENT_FUNDS = "insufficient_funds"
+    IDEMPOTENCY_KEY_REUSED = "idempotency_key_reused"
 
 
 @dataclass(frozen=True, slots=True)
@@ -54,6 +57,44 @@ class BulkPayment:
     payments: tuple[Payment, ...]
 
 
+@dataclass(frozen=True, slots=True)
+class Idempotency:
+    """Client key of a request together with the hash that tells whether a repeat is the same."""
+
+    key: str
+    request_hash: str
+
+
+@dataclass(frozen=True, slots=True)
+class AppliedRequest:
+    """A request that was applied earlier under an idempotency key."""
+
+    request_hash: str
+    bulk_payment: BulkPayment
+
+
+def hash_request(command: CreateBulkPaymentCommand) -> str:
+    """Hash the meaning of the request, not its spelling: "300" and "300.00" are the same.
+
+    The hashes are stored, so changing this format makes old keys look reused.
+    """
+    content = [
+        str(command.payer_firm_uuid),
+        [[str(p.payee_firm_uuid), p.amount_cents, p.description] for p in command.payments],
+    ]
+    return sha256(json.dumps(content).encode()).hexdigest()
+
+
+def replay(applied: AppliedRequest, idempotency: Idempotency) -> BulkPayment:
+    """Return the earlier result, unless the key now comes with a different request."""
+    if applied.request_hash != idempotency.request_hash:
+        raise RequestDeniedError(
+            error_code=DenialReason.IDEMPOTENCY_KEY_REUSED,
+            message="The Idempotency-Key was already used for a different request.",
+        )
+    return applied.bulk_payment
+
+
 def settle(command: CreateBulkPaymentCommand, firms: Iterable[Firm]) -> Settlement:
     """Accept the request as a whole or raise ``RequestDeniedError``.
 
diff --git a/src/tax_dom/payments/infra/repository.py b/src/tax_dom/payments/infra/repository.py
index c79ba98..0195a45 100644
--- a/src/tax_dom/payments/infra/repository.py
+++ b/src/tax_dom/payments/infra/repository.py
@@ -5,7 +5,14 @@ from sqlalchemy import BigInteger, Integer, column, insert, select, update, valu
 from sqlalchemy.orm import Session
 
 from tax_dom.payments.commands import CreateBulkPaymentCommand
-from tax_dom.payments.domain import BulkPayment, Firm, Payment, Settlement
+from tax_dom.payments.domain import (
+    AppliedRequest,
+    BulkPayment,
+    Firm,
+    Idempotency,
+    Payment,
+    Settlement,
+)
 from tax_dom.payments.infra.orm import BulkPaymentRow, FirmRow, PaymentRow
 
 
@@ -25,11 +32,62 @@ class PostgreSQLPaymentsRepository:
             Firm(id=row.id, uuid=UUID(row.uuid), balance_cents=row.balance_cents) for row in rows
         ]
 
-    def apply(self, command: CreateBulkPaymentCommand, settlement: Settlement) -> BulkPayment:
+    def find_applied(self, payer_uuid: UUID, idempotency_key: str) -> AppliedRequest | None:
+        row = self._session.execute(
+            select(
+                BulkPaymentRow.id,
+                BulkPaymentRow.created_at,
+                BulkPaymentRow.total_cents,
+                BulkPaymentRow.request_hash,
+            )
+            .join(FirmRow, FirmRow.id == BulkPaymentRow.payer_firm_id)
+            .where(
+                FirmRow.uuid == str(payer_uuid), BulkPaymentRow.idempotency_key == idempotency_key
+            )
+        ).one_or_none()
+        # A CHECK guarantees the hash next to every key; the type cannot express it.
+        if row is None or row.request_hash is None:
+            return None
+        payments = self._session.execute(
+            select(PaymentRow.id, FirmRow.uuid, PaymentRow.amount_cents, PaymentRow.description)
+            .join(FirmRow, FirmRow.id == PaymentRow.payee_firm_id)
+            .where(PaymentRow.bulk_payment_id == row.id)
+            .order_by(PaymentRow.position)
+        )
+        return AppliedRequest(
+            request_hash=row.request_hash,
+            bulk_payment=BulkPayment(
+                id=row.id,
+                created_at=row.created_at,
+                payer_firm_uuid=payer_uuid,
+                total_cents=row.total_cents,
+                payments=tuple(
+                    Payment(
+                        id=payment.id,
+                        payee_firm_uuid=UUID(payment.uuid),
+                        amount_cents=payment.amount_cents,
+                        description=payment.description,
+                    )
+                    for payment in payments
+                ),
+            ),
+        )
+
+    def apply(
+        self,
+        command: CreateBulkPaymentCommand,
+        settlement: Settlement,
+        idempotency: Idempotency | None,
+    ) -> BulkPayment:
         self._change_balances(settlement)
         bulk_payment = self._session.execute(
             insert(BulkPaymentRow)
-            .values(payer_firm_id=settlement.payer.id, total_cents=settlement.total_cents)
+            .values(
+                payer_firm_id=settlement.payer.id,
+                total_cents=settlement.total_cents,
+                idempotency_key=idempotency.key if idempotency else None,
+                request_hash=idempotency.request_hash if idempotency else None,
+            )
             .returning(BulkPaymentRow.id, BulkPaymentRow.created_at)
         ).one()
         payment_ids = self._insert_payments(command, settlement, bulk_payment.id)
diff --git a/src/tax_dom/payments/ports.py b/src/tax_dom/payments/ports.py
index 1420ab0..91b4bb2 100644
--- a/src/tax_dom/payments/ports.py
+++ b/src/tax_dom/payments/ports.py
@@ -4,7 +4,13 @@ from typing import Protocol
 from uuid import UUID
 
 from tax_dom.payments.commands import CreateBulkPaymentCommand
-from tax_dom.payments.domain import BulkPayment, Firm, Settlement
+from tax_dom.payments.domain import (
+    AppliedRequest,
+    BulkPayment,
+    Firm,
+    Idempotency,
+    Settlement,
+)
 
 
 class PaymentsRepository(Protocol):
@@ -16,7 +22,19 @@ class PaymentsRepository(Protocol):
         """
         ...
 
-    def apply(self, command: CreateBulkPaymentCommand, settlement: Settlement) -> BulkPayment:
+    def find_applied(self, payer_uuid: UUID, idempotency_key: str) -> AppliedRequest | None:
+        """Return the request that the payer already made with this key.
+
+        The payer must be locked: otherwise a parallel duplicate may be about to commit.
+        """
+        ...
+
+    def apply(
+        self,
+        command: CreateBulkPaymentCommand,
+        settlement: Settlement,
+        idempotency: Idempotency | None,
+    ) -> BulkPayment:
         """Move the money and store the payments; the firms must be locked."""
         ...
 
diff --git a/src/tax_dom/payments/service.py b/src/tax_dom/payments/service.py
index e0b5ba1..3db60b4 100644
--- a/src/tax_dom/payments/service.py
+++ b/src/tax_dom/payments/service.py
@@ -2,7 +2,7 @@ import logging
 from uuid import UUID
 
 from tax_dom.payments.commands import CreateBulkPaymentCommand
-from tax_dom.payments.domain import settle
+from tax_dom.payments.domain import BulkPayment, Idempotency, hash_request, replay, settle
 from tax_dom.payments.dto import BulkPaymentDTO
 from tax_dom.payments.money import format_amount
 from tax_dom.payments.ports import PaymentsRepository, TransactionManager
@@ -17,14 +17,18 @@ class BulkPaymentsService:
         self._transactions = transactions
 
     def create(
-        self, command: CreateBulkPaymentCommand, *, caller_firm_uuid: UUID
+        self,
+        command: CreateBulkPaymentCommand,
+        *,
+        caller_firm_uuid: UUID,
+        idempotency_key: str | None = None,
     ) -> BulkPaymentDTO:
         """Apply all payments in one transaction.
 
         Raise ``PermissionDeniedError`` if the caller is not the payer and ``RequestDeniedError``
-        if the request breaks a payment rule.
+        if the request breaks a payment rule. A repeat with the same idempotency key returns the
+        result of the first request and moves no money.
         """
-        firm_uuids = {command.payer_firm_uuid, *(p.payee_firm_uuid for p in command.payments)}
         outcome = "failed"
         try:
             if caller_firm_uuid != command.payer_firm_uuid:
@@ -32,12 +36,13 @@ class BulkPaymentsService:
                     error_code="payer_is_not_caller",
                     message="A firm can only pay from its own balance.",
                 )
+            idempotency = (
+                Idempotency(idempotency_key, hash_request(command)) if idempotency_key else None
+            )
             with self._transactions.begin():
-                firms = self._repository.lock_firms(firm_uuids)
-                settlement = settle(command, firms)
-                bulk_payment = self._repository.apply(command, settlement)
+                bulk_payment, is_repeated = self._apply_once(command, idempotency)
             # Set after the block: only now is the transaction committed.
-            outcome = f"applied id={bulk_payment.id}"
+            outcome = f"{'repeated' if is_repeated else 'applied'} id={bulk_payment.id}"
         except RequestDeniedError as error:
             outcome = f"denied error_code={error.error_code}"
             raise
@@ -49,6 +54,21 @@ class BulkPaymentsService:
             self._log_outcome(command, outcome)
         return BulkPaymentDTO.from_domain(bulk_payment)
 
+    def _apply_once(
+        self, command: CreateBulkPaymentCommand, idempotency: Idempotency | None
+    ) -> tuple[BulkPayment, bool]:
+        """Return the bulk payment and whether it had been applied before."""
+        firms = self._repository.lock_firms(
+            {command.payer_firm_uuid, *(p.payee_firm_uuid for p in command.payments)}
+        )
+        # Before the rules: the first request may have spent the money that they check.
+        if idempotency is not None:
+            applied = self._repository.find_applied(command.payer_firm_uuid, idempotency.key)
+            if applied is not None:
+                return replay(applied, idempotency), True
+        settlement = settle(command, firms)
+        return self._repository.apply(command, settlement, idempotency), False
+
     @staticmethod
     def _log_outcome(command: CreateBulkPaymentCommand, outcome: str) -> None:
         logger.info(
diff --git a/src/tax_dom/shared/error_handlers.py b/src/tax_dom/shared/error_handlers.py
index 0068ba1..8de4fd1 100644
--- a/src/tax_dom/shared/error_handlers.py
+++ b/src/tax_dom/shared/error_handlers.py
@@ -138,7 +138,8 @@ def _handle_database_failure(_: Request, exc: DBAPIError | PoolTimeoutError) ->
     return _error_response(
         HTTPStatus.SERVICE_UNAVAILABLE,
         error_code="database_unavailable",
-        message="The database is unavailable. It is unknown whether the request was applied.",
+        message="The database is unavailable. It is unknown whether the request was applied: "
+        "repeating it is safe only with the same Idempotency-Key.",
     )
```

</details>

<details><summary>Tool result</summary>

```
All checks passed!
24 files already formatted
0 errors, 0 warnings, 0 informations
tests: note: Common resolutions include:
tests: note:     a) using `--exclude` to avoid checking one of them,
tests: note:     b) adding `__init__.py` somewhere,
tests: note:     c) using `--explicit-package-bases` or adjusting `MYPYPATH`
Found 1 error in 1 file (errors prevented further checking)

no tests ran in 0.00s
```

</details>

## Claude · 20:53:58

Проверки запустились из подкаталога, где конфиг mypy и pytest не сработал. Повторю их из корня.

### Tool call: Bash · Run all checks from the repo root · 20:53:59

```shell
cd /Users/nikitarozkov/PycharmProjects/tax_dom; uv run ruff check . ; uv run ruff format --check . ; uv run pyright | tail -5; uv run mypy | tail -5; uv run pytest -q 2>&1 | tail -15; git status --short
```

### Tool call: Bash · Read payments sources · 20:54:00

```shell
cd /Users/nikitarozkov/PycharmProjects/tax_dom/src/tax_dom; cat payments/commands.py payments/dto.py payments/money.py payments/infra/*.py payments/dependencies.py; sed -n 98,200p payments/domain.py
```

### Tool call: Bash · Read shared sources · 20:54:01

```shell
cd /Users/nikitarozkov/PycharmProjects/tax_dom/src/tax_dom; cat shared/error_handlers.py shared/dependencies.py shared/db.py auth/dependencies.py main.py
```

### Tool call: Bash · Read migration and README · 20:54:01

```shell
cd /Users/nikitarozkov/PycharmProjects/tax_dom; cat migrations/versions/*.py; cat README.md
```

### Tool call: Bash · Read test helpers and list tests · 20:54:02

```shell
cd /Users/nikitarozkov/PycharmProjects/tax_dom; cat tests/conftest.py tests/payments/conftest.py tests/payments/database.py tests/payments/sample.py; ls -R tests; grep -n "def test" -r tests/payments
```

<details><summary>Tool result</summary>

```
All checks passed!
49 files already formatted
0 errors, 0 warnings, 0 informations
Success: no issues found in 47 source files
........................................................................ [ 51%]
...................................................................      [100%]
139 passed in 5.53s
```

</details>

<details><summary>Tool result</summary>

```
import logging
from collections.abc import Mapping
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg import errors as pg_errors
from pydantic import BaseModel, ConfigDict
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.exceptions import HTTPException

from tax_dom.shared.exceptions import (
    AppError,
    AuthenticationError,
    PermissionDeniedError,
    RequestDeniedError,
)

logger = logging.getLogger(__name__)

# PostgreSQL rolled the transaction back, so repeating the request is safe.
_ROLLED_BACK_BY_DATABASE = (
    pg_errors.LockNotAvailable,
    pg_errors.QueryCanceled,
    pg_errors.DeadlockDetected,
    pg_errors.IdleInTransactionSessionTimeout,
)


class ErrorDTO(BaseModel):
    """The only error body the API returns, whatever the status code."""

    model_config = ConfigDict(frozen=True)

    error_code: str
    message: str
    details: dict[str, object]


def register_error_handlers(app: FastAPI) -> None:
    app.exception_handler(RequestDeniedError)(_handle_request_denied)
    app.exception_handler(AuthenticationError)(_handle_unauthenticated)
    app.exception_handler(PermissionDeniedError)(_handle_permission_denied)
    app.exception_handler(RequestValidationError)(_handle_invalid_request)
    app.exception_handler(HTTPException)(_handle_http_exception)
    app.exception_handler(PoolTimeoutError)(_handle_database_failure)
    app.exception_handler(DBAPIError)(_handle_database_failure)
    app.exception_handler(Exception)(_handle_unexpected_error)


def _error_response(
    status: int,
    *,
    error_code: str,
    message: str,
    details: Mapping[str, object] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    body = ErrorDTO(error_code=error_code, message=message, details=dict(details or {}))
    return JSONResponse(jsonable_encoder(body), status_code=status, headers=headers)


def _app_error_response(
    status: int, exc: AppError, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    return _error_response(
        status,
        error_code=exc.error_code,
        message=exc.message,
        details=exc.details,
        headers=headers,
    )


def _handle_request_denied(_: Request, exc: RequestDeniedError) -> JSONResponse:
    return _app_error_response(HTTPStatus.UNPROCESSABLE_ENTITY, exc)


def _handle_unauthenticated(_: Request, exc: AuthenticationError) -> JSONResponse:
    # HTTP requires a challenge with every 401.
    return _app_error_response(HTTPStatus.UNAUTHORIZED, exc, {"WWW-Authenticate": "APIKey"})


def _handle_permission_denied(_: Request, exc: PermissionDeniedError) -> JSONResponse:
    return _app_error_response(HTTPStatus.FORBIDDEN, exc)


def _handle_invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
    # Only these fields: "input" would echo client data back and "ctx" may not be serializable.
    errors = [
        {"location": list(error["loc"]), "type": error["type"], "message": error["msg"]}
        for error in exc.errors()
    ]
    return _malformed_request_response({"errors": errors})


def _malformed_request_response(details: Mapping[str, object] | None = None) -> JSONResponse:
    return _error_response(
        HTTPStatus.UNPROCESSABLE_ENTITY,
        error_code="invalid_request",
        message="The request is malformed.",
        details=details,
    )


def _handle_http_exception(_: Request, exc: HTTPException) -> JSONResponse:
    """Cover errors raised by the framework itself, such as 404 and 405."""
    if exc.status_code == HTTPStatus.BAD_REQUEST:
        # FastAPI answers 400 to some unparsable bodies (such as invalid UTF-8) and 422 to
        # others; our contract has a single status for a malformed request.
        return _malformed_request_response()
    is_standard = exc.status_code in HTTPStatus
    return _error_response(
        exc.status_code,
        error_code=HTTPStatus(exc.status_code).name.lower() if is_standard else "http_error",
        message=str(exc.detail),
        headers=exc.headers,
    )


def _handle_database_failure(_: Request, exc: DBAPIError | PoolTimeoutError) -> JSONResponse:
    # The driver error only: the SQLAlchemy one repeats the whole statement.
    cause = exc if isinstance(exc, PoolTimeoutError) else exc.orig
    is_rolled_back = isinstance(cause, (PoolTimeoutError, *_ROLLED_BACK_BY_DATABASE))
    if not is_rolled_back and not isinstance(exc, OperationalError):
        raise exc  # A bug in our code, such as a broken constraint: answered with 500.
    logger.warning("database failure: %s: %s", type(cause).__name__, cause)
    if is_rolled_back:
        return _error_response(
            HTTPStatus.SERVICE_UNAVAILABLE,
            error_code="database_busy",
            message="The service is busy. Nothing was applied, the request can be repeated.",
        )
    # The connection may have been lost during COMMIT, so we must not claim either outcome.
    return _error_response(
        HTTPStatus.SERVICE_UNAVAILABLE,
        error_code="database_unavailable",
        message="The database is unavailable. It is unknown whether the request was applied: "
        "repeating it is safe only with the same Idempotency-Key.",
    )


def _handle_unexpected_error(_: Request, __: Exception) -> JSONResponse:
    # Starlette re-raises the exception after responding, so the server logs the traceback.
    return _error_response(
        HTTPStatus.INTERNAL_SERVER_ERROR,
        error_code="internal_error",
        message="Unexpected server error.",
    )
from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session, sessionmaker


def get_session(request: Request) -> Iterator[Session]:
    """Yield one session per request; anything not committed by a service is rolled back.

    The session is closed only after the response has been validated, which needs a free thread.
    Commit or roll back before returning, reads included: otherwise finished requests keep their
    connections while waiting for threads that are themselves waiting for a connection.
    """
    session_factory: sessionmaker[Session] = request.app.state.session_factory
    with session_factory() as session:
        yield session


type SessionDep = Annotated[Session, Depends(get_session)]
from sqlalchemy import Engine, MetaData, create_engine
from sqlalchemy.orm import DeclarativeBase

from tax_dom.shared.settings import Settings


class Base(DeclarativeBase):
    """Base of all ORM rows; explicit constraint names keep migrations reversible."""

    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


def build_engine(settings: Settings) -> Engine:
    """Create the process-wide engine; timeouts apply to every connection it opens."""
    server_options = {
        "lock_timeout": settings.db_lock_timeout_ms,
        "statement_timeout": settings.db_statement_timeout_ms,
        "idle_in_transaction_session_timeout": settings.db_idle_in_transaction_timeout_ms,
    }
    return create_engine(
        str(settings.database_url),
        # Statement parameters contain payment descriptions: keep them out of error messages.
        hide_parameters=True,
        pool_pre_ping=True,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout_seconds,
        connect_args={
            "connect_timeout": settings.db_connect_timeout_seconds,
            "options": " ".join(f"-c {name}={value}" for name, value in server_options.items()),
        },
    )
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Security
from fastapi.security import APIKeyHeader

from tax_dom.auth.api_keys import find_firm_by_api_key
from tax_dom.shared.dependencies import SessionDep
from tax_dom.shared.exceptions import AuthenticationError

_api_key_header = APIKeyHeader(
    name="X-API-Key", description="API key of the paying firm.", auto_error=False
)


def get_caller_firm_uuid(
    session: SessionDep, api_key: Annotated[str | None, Security(_api_key_header)]
) -> UUID:
    """Return the firm that owns the API key of the request."""
    firm_uuid = None
    if api_key:
        # The transaction ends here: the handler runs in another thread, and a connection kept
        # in between could stall the pool.
        with session.begin():
            firm_uuid = find_firm_by_api_key(session, api_key)
    if firm_uuid is None:
        # One answer for both cases; the key itself is never logged or returned.
        raise AuthenticationError(
            error_code="invalid_api_key", message="The X-API-Key header is missing or unknown."
        )
    return firm_uuid


type CallerFirmUuidDep = Annotated[UUID, Depends(get_caller_firm_uuid)]
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from anyio.to_thread import current_default_thread_limiter
from fastapi import FastAPI
from sqlalchemy.orm import sessionmaker

from tax_dom.payments.api import router as payments_router
from tax_dom.shared.db import build_engine
from tax_dom.shared.error_handlers import register_error_handlers
from tax_dom.shared.settings import Settings, get_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the application; run it with ``uvicorn --factory tax_dom.main:create_app``."""
    app_settings = settings or get_settings()
    # Uvicorn configures only its own loggers; without this, INFO records of ours are dropped.
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        # Handlers run in this thread pool and each needs at most one connection. With more
        # threads than connections the surplus would only wait for the pool and time out.
        # This holds only if a handler ends its transaction before returning: FastAPI validates
        # the response in the same pool, while the session is still open.
        current_default_thread_limiter().total_tokens = (
            app_settings.db_pool_size + app_settings.db_max_overflow
        )
        engine = build_engine(app_settings)
        app.state.session_factory = sessionmaker(engine, expire_on_commit=False)
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(title="Firm Payments", version="0.1.0", lifespan=lifespan)
    register_error_handlers(app)
    app.include_router(payments_router)
    return app
```

</details>

<details><summary>Tool result</summary>

```
"""create payment tables

Revision ID: 0001
Revises:
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "firms",
        sa.Column("id", sa.Integer(), sa.Identity(always=False), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("balance_cents", sa.BigInteger(), nullable=False),
        sa.Column("uuid", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "uuid ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'",
            name=op.f("ck_firms_uuid_canonical"),
        ),
        sa.CheckConstraint("balance_cents >= 0", name=op.f("ck_firms_balance_not_negative")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_firms")),
        sa.UniqueConstraint("uuid", name=op.f("uq_firms_uuid")),
    )
    op.create_table(
        "api_keys",
        sa.Column("id", sa.Integer(), sa.Identity(always=False), nullable=False),
        sa.Column("firm_id", sa.Integer(), nullable=False),
        sa.Column("key_hash", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "key_hash ~ '^[0-9a-f]{64}$'", name=op.f("ck_api_keys_key_hash_is_sha256")
        ),
        sa.ForeignKeyConstraint(["firm_id"], ["firms.id"], name=op.f("fk_api_keys_firm_id_firms")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_api_keys")),
        sa.UniqueConstraint("key_hash", name=op.f("uq_api_keys_key_hash")),
    )
    op.create_table(
        "bulk_payments",
        sa.Column("id", sa.Integer(), sa.Identity(always=False), nullable=False),
        sa.Column("payer_firm_id", sa.Integer(), nullable=False),
        sa.Column("total_cents", sa.BigInteger(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.Text(), nullable=True),
        sa.Column("request_hash", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "(idempotency_key IS NULL) = (request_hash IS NULL)",
            name=op.f("ck_bulk_payments_key_with_request_hash"),
        ),
        sa.CheckConstraint(
            "char_length(idempotency_key) BETWEEN 1 AND 255",
            name=op.f("ck_bulk_payments_idempotency_key_length"),
        ),
        sa.CheckConstraint(
            "request_hash ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_bulk_payments_request_hash_is_sha256"),
        ),
        sa.CheckConstraint("total_cents > 0", name=op.f("ck_bulk_payments_total_positive")),
        sa.ForeignKeyConstraint(
            ["payer_firm_id"], ["firms.id"], name=op.f("fk_bulk_payments_payer_firm_id_firms")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bulk_payments")),
        sa.UniqueConstraint("id", "payer_firm_id", name=op.f("uq_bulk_payments_id_payer_firm_id")),
        sa.UniqueConstraint(
            "payer_firm_id",
            "idempotency_key",
            name=op.f("uq_bulk_payments_payer_firm_id_idempotency_key"),
        ),
    )
    op.create_table(
        "payments",
        sa.Column("id", sa.Integer(), sa.Identity(always=False), nullable=False),
        sa.Column("bulk_payment_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("payer_firm_id", sa.Integer(), nullable=False),
        sa.Column("payee_firm_id", sa.Integer(), nullable=False),
        sa.Column("amount_cents", sa.BigInteger(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.CheckConstraint("amount_cents > 0", name=op.f("ck_payments_amount_positive")),
        sa.CheckConstraint(
            "payer_firm_id <> payee_firm_id", name=op.f("ck_payments_payer_is_not_payee")
        ),
        sa.CheckConstraint("position >= 0", name=op.f("ck_payments_position_not_negative")),
        sa.ForeignKeyConstraint(
            ["bulk_payment_id", "payer_firm_id"],
            ["bulk_payments.id", "bulk_payments.payer_firm_id"],
            name=op.f("fk_payments_bulk_payment_id_payer_firm_id_bulk_payments"),
        ),
        sa.ForeignKeyConstraint(
            ["payee_firm_id"], ["firms.id"], name=op.f("fk_payments_payee_firm_id_firms")
        ),
        sa.ForeignKeyConstraint(
            ["payer_firm_id"], ["firms.id"], name=op.f("fk_payments_payer_firm_id_firms")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payments")),
        sa.UniqueConstraint(
            "bulk_payment_id", "position", name=op.f("uq_payments_bulk_payment_id_position")
        ),
    )


def downgrade() -> None:
    op.drop_table("payments")
    op.drop_table("bulk_payments")
    op.drop_table("api_keys")
    op.drop_table("firms")
"""use the time of the insert for bulk_payments.created_at

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.alter_column("bulk_payments", "created_at", server_default=sa.text("clock_timestamp()"))


def downgrade() -> None:
    op.alter_column("bulk_payments", "created_at", server_default=sa.text("now()"))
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
- Issue, rotate and revoke API keys; add users and roles.
- Keep a double-entry ledger, so that every balance can be derived from its history.
- Add metrics, tracing, rate limiting and a limit on the size of a request body.
```

</details>

<details><summary>Tool result</summary>

```
from collections.abc import Sized
from typing import Annotated
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    WithJsonSchema,
)

from tax_dom.payments.money import AMOUNT_PATTERN, parse_amount

# Not in the brief: keeps the locks on other firms short.
MAX_PAYMENTS = 1000
MAX_DESCRIPTION_LENGTH = 1000


def _without_nul(value: str) -> str:
    """Reject the one character that JSON can express but PostgreSQL cannot store."""
    if "\x00" in value:
        raise ValueError("must not contain NUL characters")
    return value


def _within_payment_limit(value: object) -> object:
    """Check the length before the items: otherwise every invalid item is reported.

    A small body with a long list of invalid items would then produce a huge response.
    """
    if isinstance(value, Sized) and len(value) > MAX_PAYMENTS:
        raise ValueError(f"must contain at most {MAX_PAYMENTS} payments")
    return value


class PaymentCommand(BaseModel):
    """One payment to one firm."""

    model_config = ConfigDict(frozen=True)

    # Parsed to cents once, here; the schema still documents the string the client sends.
    amount_cents: Annotated[
        int,
        BeforeValidator(parse_amount),
        WithJsonSchema(
            {
                "type": "string",
                "pattern": AMOUNT_PATTERN,
                "description": "Positive amount in US dollars with at most 2 decimal places.",
            }
        ),
    ] = Field(alias="amount")
    payee_firm_uuid: UUID
    description: Annotated[
        str, Field(max_length=MAX_DESCRIPTION_LENGTH), AfterValidator(_without_nul)
    ]


class CreateBulkPaymentCommand(BaseModel):
    """Request body: payments of a single firm that are applied together or not at all."""

    model_config = ConfigDict(
        frozen=True,
        json_schema_extra={
            "example": {
                "payer_firm_uuid": "3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41",
                "payments": [
                    {
                        "amount": "1200.75",
                        "payee_firm_uuid": "8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10",
                        "description": "Bookkeeping cleanup, 3 clients",
                    }
                ],
            }
        },
    )

    payer_firm_uuid: UUID
    payments: Annotated[
        tuple[PaymentCommand, ...],
        Field(min_length=1, max_length=MAX_PAYMENTS),
        BeforeValidator(_within_payment_limit),
    ]

    @property
    def total_cents(self) -> int:
        return sum(payment.amount_cents for payment in self.payments)
from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from tax_dom.payments.domain import BulkPayment
from tax_dom.payments.money import format_amount

DollarAmount = Annotated[str, Field(description="US dollars with 2 decimal places.")]


class PaymentDTO(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: int
    payee_firm_uuid: UUID
    amount: DollarAmount
    description: str


class BulkPaymentDTO(BaseModel):
    """An applied bulk payment; payments are in the order of the request."""

    model_config = ConfigDict(
        frozen=True,
        json_schema_extra={
            "example": {
                "id": 1,
                "created_at": "2026-08-31T12:00:00Z",
                "payer_firm_uuid": "3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41",
                "total_amount": "1200.75",
                "payments": [
                    {
                        "id": 1,
                        "payee_firm_uuid": "8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10",
                        "amount": "1200.75",
                        "description": "Bookkeeping cleanup, 3 clients",
                    }
                ],
            }
        },
    )

    id: int
    created_at: datetime
    payer_firm_uuid: UUID
    total_amount: DollarAmount
    payments: tuple[PaymentDTO, ...]

    @classmethod
    def from_domain(cls, bulk_payment: BulkPayment) -> Self:
        return cls(
            id=bulk_payment.id,
            created_at=bulk_payment.created_at,
            payer_firm_uuid=bulk_payment.payer_firm_uuid,
            total_amount=format_amount(bulk_payment.total_cents),
            payments=tuple(
                PaymentDTO(
                    id=payment.id,
                    payee_firm_uuid=payment.payee_firm_uuid,
                    amount=format_amount(payment.amount_cents),
                    description=payment.description,
                )
                for payment in bulk_payment.payments
            ),
        )
"""Conversion between dollar strings of the API and the integer cents used everywhere else."""

import re
from decimal import Decimal

# No sign, exponent, spaces, separators or leading zeros. Twelve digits keep the total of the
# largest request far below the BIGINT limit.
AMOUNT_PATTERN = r"^(0|[1-9][0-9]{0,11})(\.[0-9]{1,2})?$"


def parse_amount(value: object) -> int:
    """Return the amount in cents; raise ``ValueError`` unless it is a positive dollar string."""
    # fullmatch, because "$" alone would accept a trailing newline.
    if not isinstance(value, str) or re.fullmatch(AMOUNT_PATTERN, value) is None:
        raise ValueError(
            "must be a string with up to 12 digits and at most 2 decimal places, like '1200.75'"
        )
    cents = int(Decimal(value) * 100)
    if cents == 0:
        raise ValueError("must be greater than zero")
    return cents


def format_amount(cents: int) -> str:
    """Return the amount in dollars, always with two decimal places."""
    return f"{Decimal(cents) / 100:.2f}"
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from tax_dom.shared.db import Base


class FirmRow(Base):
    __tablename__ = "firms"
    __table_args__ = (
        CheckConstraint("balance_cents >= 0", name="balance_not_negative"),
        # Requests are looked up by the canonical form, so any other spelling is unreachable.
        CheckConstraint(
            "uuid ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'",
            name="uuid_canonical",
        ),
    )

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    balance_cents: Mapped[int] = mapped_column(BigInteger)
    uuid: Mapped[str] = mapped_column(Text, unique=True)


class BulkPaymentRow(Base):
    """One applied request; denied requests are not stored."""

    __tablename__ = "bulk_payments"
    __table_args__ = (
        # NULL keys are distinct, so requests without a key never conflict.
        UniqueConstraint("payer_firm_id", "idempotency_key"),
        # Redundant on its own: the target of the composite foreign key in payments.
        UniqueConstraint("id", "payer_firm_id"),
        CheckConstraint("total_cents > 0", name="total_positive"),
        CheckConstraint(
            "(idempotency_key IS NULL) = (request_hash IS NULL)", name="key_with_request_hash"
        ),
        CheckConstraint(
            "char_length(idempotency_key) BETWEEN 1 AND 255", name="idempotency_key_length"
        ),
        CheckConstraint("request_hash ~ '^[0-9a-f]{64}$'", name="request_hash_is_sha256"),
    )

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    payer_firm_id: Mapped[int] = mapped_column(ForeignKey("firms.id"))
    total_cents: Mapped[int] = mapped_column(BigInteger)
    # Not now(): that is the start of the transaction, before it waited for the locks.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    idempotency_key: Mapped[str | None] = mapped_column(Text)
    request_hash: Mapped[str | None] = mapped_column(Text)


class PaymentRow(Base):
    __tablename__ = "payments"
    __table_args__ = (
        # Keeps the order of the request and serves as the index for reading it back.
        UniqueConstraint("bulk_payment_id", "position"),
        # The payer of a payment is always the payer of its request.
        ForeignKeyConstraint(
            ["bulk_payment_id", "payer_firm_id"],
            ["bulk_payments.id", "bulk_payments.payer_firm_id"],
        ),
        CheckConstraint("amount_cents > 0", name="amount_positive"),
        CheckConstraint("payer_firm_id <> payee_firm_id", name="payer_is_not_payee"),
        CheckConstraint("position >= 0", name="position_not_negative"),
    )

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    bulk_payment_id: Mapped[int]
    position: Mapped[int]
    payer_firm_id: Mapped[int] = mapped_column(ForeignKey("firms.id"))
    payee_firm_id: Mapped[int] = mapped_column(ForeignKey("firms.id"))
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    description: Mapped[str] = mapped_column(Text)
from collections.abc import Collection
from uuid import UUID

from sqlalchemy import BigInteger, Integer, column, insert, select, update, values
from sqlalchemy.orm import Session

from tax_dom.payments.commands import CreateBulkPaymentCommand
from tax_dom.payments.domain import (
    AppliedRequest,
    BulkPayment,
    Firm,
    Idempotency,
    Payment,
    Settlement,
)
from tax_dom.payments.infra.orm import BulkPaymentRow, FirmRow, PaymentRow


class PostgreSQLPaymentsRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def lock_firms(self, uuids: Collection[UUID]) -> list[Firm]:
        # ORDER BY is what prevents deadlocks: PostgreSQL locks the rows in the sorted order.
        rows = self._session.execute(
            select(FirmRow.id, FirmRow.uuid, FirmRow.balance_cents)
            .where(FirmRow.uuid.in_([str(uuid) for uuid in uuids]))
            .order_by(FirmRow.id)
            .with_for_update()
        )
        return [
            Firm(id=row.id, uuid=UUID(row.uuid), balance_cents=row.balance_cents) for row in rows
        ]

    def find_applied(self, payer_uuid: UUID, idempotency_key: str) -> AppliedRequest | None:
        row = self._session.execute(
            select(
                BulkPaymentRow.id,
                BulkPaymentRow.created_at,
                BulkPaymentRow.total_cents,
                BulkPaymentRow.request_hash,
            )
            .join(FirmRow, FirmRow.id == BulkPaymentRow.payer_firm_id)
            .where(
                FirmRow.uuid == str(payer_uuid), BulkPaymentRow.idempotency_key == idempotency_key
            )
        ).one_or_none()
        # A CHECK guarantees the hash next to every key; the type cannot express it.
        if row is None or row.request_hash is None:
            return None
        payments = self._session.execute(
            select(PaymentRow.id, FirmRow.uuid, PaymentRow.amount_cents, PaymentRow.description)
            .join(FirmRow, FirmRow.id == PaymentRow.payee_firm_id)
            .where(PaymentRow.bulk_payment_id == row.id)
            .order_by(PaymentRow.position)
        )
        return AppliedRequest(
            request_hash=row.request_hash,
            bulk_payment=BulkPayment(
                id=row.id,
                created_at=row.created_at,
                payer_firm_uuid=payer_uuid,
                total_cents=row.total_cents,
                payments=tuple(
                    Payment(
                        id=payment.id,
                        payee_firm_uuid=UUID(payment.uuid),
                        amount_cents=payment.amount_cents,
                        description=payment.description,
                    )
                    for payment in payments
                ),
            ),
        )

    def apply(
        self,
        command: CreateBulkPaymentCommand,
        settlement: Settlement,
        idempotency: Idempotency | None,
    ) -> BulkPayment:
        self._change_balances(settlement)
        bulk_payment = self._session.execute(
            insert(BulkPaymentRow)
            .values(
                payer_firm_id=settlement.payer.id,
                total_cents=settlement.total_cents,
                idempotency_key=idempotency.key if idempotency else None,
                request_hash=idempotency.request_hash if idempotency else None,
            )
            .returning(BulkPaymentRow.id, BulkPaymentRow.created_at)
        ).one()
        payment_ids = self._insert_payments(command, settlement, bulk_payment.id)
        return BulkPayment(
            id=bulk_payment.id,
            created_at=bulk_payment.created_at,
            payer_firm_uuid=command.payer_firm_uuid,
            total_cents=settlement.total_cents,
            payments=tuple(
                Payment(
                    id=payment_ids[position],
                    payee_firm_uuid=payment.payee_firm_uuid,
                    amount_cents=payment.amount_cents,
                    description=payment.description,
                )
                for position, payment in enumerate(command.payments)
            ),
        )

    def _change_balances(self, settlement: Settlement) -> None:
        changes = [(settlement.payer.id, -settlement.total_cents)] + [
            (settlement.payee_ids[uuid], cents) for uuid, cents in settlement.credits_cents.items()
        ]
        change = values(
            column("firm_id", Integer), column("cents", BigInteger), name="change"
        ).data(changes)
        self._session.execute(
            update(FirmRow)
            .where(FirmRow.id == change.c.firm_id)
            .values(balance_cents=FirmRow.balance_cents + change.c.cents)
            .execution_options(synchronize_session=False)
        )

    def _insert_payments(
        self, command: CreateBulkPaymentCommand, settlement: Settlement, bulk_payment_id: int
    ) -> dict[int, int]:
        """Insert all payments at once and return their ids by position in the request."""
        rows = self._session.execute(
            insert(PaymentRow).returning(PaymentRow.position, PaymentRow.id),
            [
                {
                    "bulk_payment_id": bulk_payment_id,
                    "position": position,
                    "payer_firm_id": settlement.payer.id,
                    "payee_firm_id": settlement.payee_ids[payment.payee_firm_uuid],
                    "amount_cents": payment.amount_cents,
                    "description": payment.description,
                }
                for position, payment in enumerate(command.payments)
            ],
        )
        return {row.position: row.id for row in rows}
from typing import Annotated

from fastapi import Depends

from tax_dom.payments.infra.repository import PostgreSQLPaymentsRepository
from tax_dom.payments.service import BulkPaymentsService
from tax_dom.shared.dependencies import SessionDep


def get_bulk_payments_service(session: SessionDep) -> BulkPaymentsService:
    return BulkPaymentsService(
        repository=PostgreSQLPaymentsRepository(session), transactions=session
    )


type BulkPaymentsServiceDep = Annotated[BulkPaymentsService, Depends(get_bulk_payments_service)]
def settle(command: CreateBulkPaymentCommand, firms: Iterable[Firm]) -> Settlement:
    """Accept the request as a whole or raise ``RequestDeniedError``.

    ``firms`` are the firms of the request that exist. Their rows must be locked by the caller:
    a balance read without a lock may already be spent by another request.
    """
    credits_cents: Counter[UUID] = Counter()
    for payment in command.payments:
        credits_cents[payment.payee_firm_uuid] += payment.amount_cents

    payer_uuid = command.payer_firm_uuid
    if payer_uuid in credits_cents:
        raise RequestDeniedError(
            error_code=DenialReason.SELF_PAYMENT, message="A firm cannot pay itself."
        )

    firms_by_uuid = {firm.uuid: firm for firm in firms}
    unknown = [uuid for uuid in (payer_uuid, *credits_cents) if uuid not in firms_by_uuid]
    if unknown:
        raise RequestDeniedError(
            error_code=DenialReason.UNKNOWN_FIRM,
            message="Some firms of the request do not exist.",
            details={"firm_uuids": [str(uuid) for uuid in unknown]},
        )

    payer = firms_by_uuid[payer_uuid]
    total_cents = command.total_cents
    if payer.balance_cents < total_cents:
        # The balance itself is left out: error bodies tend to end up in third-party logs.
        raise RequestDeniedError(
            error_code=DenialReason.INSUFFICIENT_FUNDS,
            message="The balance does not cover all payments of the request.",
            details={"required_amount": format_amount(total_cents)},
        )
    return Settlement(
        payer=payer,
        payee_ids={uuid: firms_by_uuid[uuid].id for uuid in credits_cents},
        total_cents=total_cents,
        credits_cents=credits_cents,
    )
```

</details>

<details><summary>Tool result</summary>

```
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, NullPool, create_engine, text
from testcontainers.community.postgres import PostgresContainer
from testcontainers.core.config import testcontainers_config

from tax_dom.shared.settings import Settings

PYPROJECT = Path(__file__).parent.parent / "pyproject.toml"

# The cleanup container (Ryuk) fails at random: testcontainers may ask for its port before Docker
# has published it. The fixture below removes the database itself; only a killed run leaks it.
testcontainers_config.ryuk_disabled = True


def build_alembic_config(database_url: str) -> Config:
    config = Config(toml_file=PYPROJECT)
    config.attributes["database_url"] = database_url
    return config


@pytest.fixture(scope="session")
def postgres() -> Iterator[PostgresContainer]:
    with PostgresContainer("postgres:17-alpine", driver="psycopg") as container:
        yield container


@pytest.fixture(scope="session")
def database_url(postgres: PostgresContainer) -> str:
    """URL of the shared test database, migrated to the latest revision."""
    url = postgres.get_connection_url()
    command.upgrade(build_alembic_config(url), "head")
    return url


@pytest.fixture
def settings(database_url: str) -> Settings:
    return Settings.model_validate({"database_url": database_url})


@pytest.fixture
def connection(database_url: str) -> Iterator[Connection]:
    """A connection whose changes are rolled back after the test."""
    with create_engine(database_url, poolclass=NullPool).connect() as connection:
        yield connection


@pytest.fixture
def engine(database_url: str) -> Iterator[Engine]:
    """An engine for tests that commit; all tables are emptied afterwards."""
    engine = create_engine(database_url, poolclass=NullPool)
    yield engine
    with engine.begin() as connection:
        connection.execute(
            text("TRUNCATE firms, bulk_payments, payments, api_keys RESTART IDENTITY")
        )
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from tax_dom.auth.api_keys import hash_api_key
from tax_dom.main import create_app
from tax_dom.shared.settings import Settings
from tests.payments.sample import API_KEYS, BALANCES


@pytest.fixture
def db(engine: Engine) -> Engine:
    """The database with the three firms of the brief and their API keys."""
    with engine.begin() as connection:
        connection.execute(
            text("INSERT INTO firms (name, balance_cents, uuid) VALUES (:uuid, :balance, :uuid)"),
            [{"uuid": uuid, "balance": balance} for uuid, balance in BALANCES.items()],
        )
        connection.execute(
            text(
                "INSERT INTO api_keys (firm_id, key_hash) SELECT id, :hash FROM firms "
                "WHERE uuid = :uuid"
            ),
            [{"uuid": uuid, "hash": hash_api_key(key)} for uuid, key in API_KEYS.items()],
        )
    return engine


@pytest.fixture
def client(settings: Settings, db: Engine) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as client:
        yield client
import time

from sqlalchemy import Engine, text


def read_balances(engine: Engine) -> dict[str, int]:
    with engine.connect() as connection:
        rows = connection.execute(text("SELECT uuid, balance_cents FROM firms"))
        return {row.uuid: row.balance_cents for row in rows}


def count_rows(engine: Engine, table: str) -> int:
    with engine.connect() as connection:
        count: int = connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()
        return count


def wait_for_blocked_queries(engine: Engine, count: int) -> None:
    """Return once ``count`` queries wait for a lock, so that tests do not rely on sleeping."""
    deadline = time.monotonic() + 5
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        while time.monotonic() < deadline:
            blocked: int = connection.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE wait_event_type = 'Lock' AND datname = current_database()"
                )
            ).scalar_one()
            if blocked >= count:
                return
            time.sleep(0.01)
    raise AssertionError(f"expected {count} blocked queries")
"""The sample of the brief."""

from typing import Any

from fastapi.testclient import TestClient
from httpx2 import Response

PINECREST = "3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41"
LOPEZ = "8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10"
NAIR = "e5f18b3c-2a9d-4c07-8e6b-1d4a7f9c3b25"
UNKNOWN = "00000000-0000-4000-8000-000000000000"

BALANCES = {PINECREST: 5_000_000, LOPEZ: 50_000, NAIR: 200_000}
API_KEYS = {uuid: f"test-key-of-{uuid}" for uuid in BALANCES}


# Any: raw JSON bodies.
def payment(payee: str, amount: str, description: str = "") -> dict[str, Any]:
    return {"amount": amount, "payee_firm_uuid": payee, "description": description}


def bulk_payment(payer: str, *payments: dict[str, Any]) -> dict[str, Any]:
    return {"payer_firm_uuid": payer, "payments": list(payments)}


SAMPLE_REQUEST = bulk_payment(
    PINECREST,
    payment(NAIR, "6250", "Overflow returns, August 2026"),
    payment(NAIR, "5800.5", "Amended returns, August 2026"),
    payment(LOPEZ, "1200.75", "Bookkeeping cleanup, 3 clients"),
)


def pay(client: TestClient, request: dict[str, Any], key: str | None = None) -> Response:
    """Send the request with the API key of its payer."""
    headers = {"X-API-Key": API_KEYS[request["payer_firm_uuid"]]}
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post("/bulk-payments", json=request, headers=headers)
__init__.py
__pycache__
conftest.py
payments
shared
test_migrations.py

tests/__pycache__:
__init__.cpython-314.pyc
conftest.cpython-314-pytest-9.2.0.pyc
conftest.cpython-314.pyc
test_migrations.cpython-314-pytest-9.2.0.pyc

tests/payments:
__init__.py
__pycache__
conftest.py
database.py
fakes.py
sample.py
test_api.py
test_commands.py
test_concurrency.py
test_domain.py
test_idempotency.py
test_money.py
test_schema.py
test_service.py

tests/payments/__pycache__:
__init__.cpython-314.pyc
conftest.cpython-314-pytest-9.2.0.pyc
database.cpython-314.pyc
fakes.cpython-314.pyc
sample.cpython-314.pyc
test_api.cpython-314-pytest-9.2.0.pyc
test_commands.cpython-314-pytest-9.2.0.pyc
test_concurrency.cpython-314-pytest-9.2.0.pyc
test_domain.cpython-314-pytest-9.2.0.pyc
test_idempotency.cpython-314-pytest-9.2.0.pyc
test_money.cpython-314-pytest-9.2.0.pyc
test_schema.cpython-314-pytest-9.2.0.pyc
test_service.cpython-314-pytest-9.2.0.pyc
test_zz_probe.cpython-314-pytest-9.2.0.pyc

tests/shared:
__init__.py
__pycache__
test_db.py
test_error_handlers.py
test_settings.py

tests/shared/__pycache__:
__init__.cpython-314.pyc
test_db.cpython-314-pytest-9.2.0.pyc
test_error_handlers.cpython-314-pytest-9.2.0.pyc
test_settings.cpython-314-pytest-9.2.0.pyc
tests/payments/test_concurrency.py:24:def test_simultaneous_requests_cannot_spend_the_same_money(
tests/payments/test_concurrency.py:48:def test_firms_are_locked_in_id_order_whoever_pays(client: TestClient, db: Engine) -> None:
tests/payments/test_concurrency.py:76:def test_firms_paying_each_other_do_not_deadlock(
tests/payments/test_idempotency.py:27:def test_repeat_returns_first_result_and_moves_no_money(client: TestClient, db: Engine) -> None:
tests/payments/test_idempotency.py:39:def test_key_reused_for_different_request_is_denied(client: TestClient, db: Engine) -> None:
tests/payments/test_idempotency.py:50:def test_denied_request_does_not_use_up_its_key(client: TestClient, db: Engine) -> None:
tests/payments/test_idempotency.py:65:def test_firms_can_use_the_same_key(client: TestClient, db: Engine) -> None:
tests/payments/test_idempotency.py:75:def test_requests_without_key_are_applied_every_time(client: TestClient, db: Engine) -> None:
tests/payments/test_idempotency.py:85:def test_invalid_key_is_rejected(client: TestClient, db: Engine, key: str) -> None:
tests/payments/test_idempotency.py:93:def test_longest_key_is_accepted(client: TestClient) -> None:
tests/payments/test_idempotency.py:97:def test_parallel_duplicates_are_applied_once(settings: Settings, db: Engine) -> None:
tests/payments/test_idempotency.py:122:def test_request_hash_ignores_spelling() -> None:
tests/payments/test_idempotency.py:141:def test_request_hash_depends_on_every_field(other: dict[str, Any]) -> None:
tests/payments/test_idempotency.py:145:def test_request_hash_format_is_stable() -> None:
tests/payments/test_schema.py:95:def test_broken_invariant_is_rejected_by_database(
tests/payments/test_schema.py:102:def test_same_idempotency_key_of_another_firm_is_accepted(rows: Connection) -> None:
tests/payments/test_schema.py:111:def test_repeated_requests_without_idempotency_key_are_accepted(rows: Connection) -> None:
tests/payments/test_schema.py:117:def test_balance_above_32_bits_is_stored(rows: Connection) -> None:
tests/payments/test_service.py:17:def test_accepted_request_is_committed_and_logged_without_descriptions(
tests/payments/test_service.py:36:def test_denied_request_is_rolled_back_and_logged(caplog: pytest.LogCaptureFixture) -> None:
tests/payments/test_service.py:51:def test_unexpected_failure_is_logged_with_payer_and_total(
tests/payments/test_service.py:69:def test_payment_from_another_firm_is_denied_before_locking(
tests/payments/test_service.py:86:def test_repeated_request_is_logged_as_repeated(caplog: pytest.LogCaptureFixture) -> None:
tests/payments/test_domain.py:27:def test_sample_request_adds_up_payments_to_the_same_payee() -> None:
tests/payments/test_domain.py:37:def test_total_equal_to_balance_is_accepted() -> None:
tests/payments/test_domain.py:43:def test_total_one_cent_above_balance_is_denied_without_revealing_balance() -> None:
tests/payments/test_domain.py:51:def test_all_unknown_firms_are_reported_once() -> None:
tests/payments/test_domain.py:61:def test_unknown_payer_is_denied() -> None:
tests/payments/test_domain.py:68:def test_payment_to_itself_is_denied() -> None:
tests/payments/test_money.py:20:def test_parse_amount_valid_string_returns_exact_cents(value: str, cents: int) -> None:
tests/payments/test_money.py:31:def test_parse_amount_invalid_value_fails(value: object) -> None:
tests/payments/test_money.py:40:def test_format_amount_returns_two_decimal_places(cents: int, text: str) -> None:
tests/payments/test_commands.py:19:def test_uuid_spelling_does_not_matter() -> None:
tests/payments/test_commands.py:25:def test_unknown_fields_are_ignored() -> None:
tests/payments/test_commands.py:32:def test_number_of_payments_within_limit_is_accepted(count: int) -> None:
tests/payments/test_commands.py:39:def test_number_of_payments_outside_limit_is_rejected(count: int) -> None:
tests/payments/test_commands.py:45:def test_storable_description_is_kept_as_is(description: str) -> None:
tests/payments/test_commands.py:52:def test_description_that_cannot_be_stored_is_rejected(description: object) -> None:
tests/payments/test_commands.py:57:def test_invalid_amount_is_reported_under_its_json_name() -> None:
tests/payments/test_commands.py:64:def test_schema_example_is_valid_and_amount_is_documented_as_string() -> None:
tests/payments/test_commands.py:71:def test_oversized_list_is_rejected_before_its_items_are_validated() -> None:
tests/payments/test_api.py:27:def test_sample_request_moves_money_and_stores_payments(client: TestClient, db: Engine) -> None:
tests/payments/test_api.py:48:def test_response_describes_created_payments_in_request_order(
tests/payments/test_api.py:69:def test_largest_request_is_applied(client: TestClient, db: Engine) -> None:
tests/payments/test_api.py:79:def test_request_for_the_whole_balance_is_applied(client: TestClient, db: Engine) -> None:
tests/payments/test_api.py:113:def test_denied_request_changes_nothing(
tests/payments/test_api.py:125:def test_failure_after_first_write_rolls_everything_back(settings: Settings, db: Engine) -> None:
tests/payments/test_api.py:144:def test_created_at_is_the_time_of_the_transfer_not_of_the_wait(
tests/payments/test_api.py:159:def test_request_without_valid_api_key_returns_401(
tests/payments/test_api.py:170:def test_stranger_learns_nothing_about_the_body(client: TestClient) -> None:
tests/payments/test_api.py:176:def test_api_key_of_another_firm_returns_403(client: TestClient, db: Engine) -> None:
tests/payments/test_api.py:186:def test_locked_firm_returns_503_and_changes_nothing(
tests/payments/test_api.py:206:def test_connection_lost_during_payment_returns_503_and_logs_the_payer(
tests/payments/test_api.py:232:def test_unreachable_database_returns_503() -> None:
tests/payments/test_api.py:244:def test_more_requests_than_connections_do_not_stall_the_pool(
```

</details>

### Tool call: Bash · Run tests against deliberately broken code in a scratch copy · 20:54:35

```shell
S=/private/tmp/claude-501/s/854299034097/scratchpad; R=/Users/nikitarozkov/PycharmProjects/tax_dom
mkdir -p $S/copy && cd $R && git archive HEAD | tar -x -C $S/copy && cd $S/copy
cat > $S/mut.py <<'E'
import subprocess, pathlib, os
S="src/tax_dom/payments/"
R=S+"infra/repository.py"; V=S+"service.py"; D=S+"domain.py"; A=S+"api.py"
look='''        if idempotency is not None:
            applied = self._repository.find_applied(command.payer_firm_uuid, idempotency.key)
            if applied is not None:
                return replay(applied, idempotency), True
'''
lock='''        firms = self._repository.lock_firms(
            {command.payer_firm_uuid, *(p.payee_firm_uuid for p in command.payments)}
        )
'''
st="        settlement = settle(command, firms)\n"
M={
"baseline":(R,[]),
"no FOR UPDATE":(R,[("            .with_for_update()\n","")]),
"lookup before lock":(V,[(look,""),(lock,look+lock)]),
"lookup after settle":(V,[(look,""),(st,st+look)]),
"replay: no ORDER BY position":(R,[("            .order_by(PaymentRow.position)\n","")]),
"replay: ORDER BY position DESC":(R,[("order_by(PaymentRow.position)","order_by(PaymentRow.position.desc())")]),
"lookup ignores payer":(R,[("FirmRow.uuid == str(payer_uuid), ","")]),
"replay ignores hash":(D,[("if applied.request_hash != idempotency.request_hash:","if False:")]),
"no pattern":(A,[('            pattern=r"^[\\x20-\\x7e]+$",\n',"")]),
"no max_length":(A,[("            max_length=255,\n","")]),
}
for n,(f,rs) in M.items():
    p=pathlib.Path(f); o=p.read_text(); t=o
    for a,b in rs:
        assert t.count(a)==1,(n,a,t.count(a)); t=t.replace(a,b)
    p.write_text(t)
    r=subprocess.run(["uv","run","pytest","-q","--tb=no","-p","no:cacheprovider"],capture_output=True,text=True)
    p.write_text(o)
    print("==",n,"\n  "+"\n  ".join(l[:170] for l in r.stdout.splitlines() if l.startswith(("FAILED","ERROR")) or " passed" in l or " failed" in l), r.stderr[-300:] if n=="baseline" else "",flush=True)
E
uv sync -q; uv run python -c "import tax_dom;print(tax_dom.__file__)"; python3 $S/mut.py
```

### Tool call: Bash · Probe header edge cases and README coverage · 20:54:38

```shell
cd /Users/nikitarozkov/PycharmProjects/tax_dom
cat > /private/tmp/claude-501/s/854299034097/scratchpad/probe.py <<'E'
from typing import Annotated
from fastapi import FastAPI, Header
from fastapi.testclient import TestClient
app=FastAPI()
@app.get("/")
def f(idempotency_key: Annotated[str|None, Header(min_length=1,max_length=255,pattern=r"^[\x20-\x7e]+$")]=None): return idempotency_key
c=TestClient(app)
for h in ([(b"idempotency-key",b"a"),(b"idempotency-key",b"b")],[(b"idempotency-key",b"\xc3\xa9")],[(b"idempotency-key",b"a\n")],[(b"idempotency-key",b"")]):
    r=c.get("/",headers=h); print(h,r.status_code,r.text[:120])
E
uv run python /private/tmp/claude-501/s/854299034097/scratchpad/probe.py; grep -n -i "255\|ascii\|expire\|forever" README.md
```

<details><summary>Tool result</summary>

```
warning: `VIRTUAL_ENV=/Users/nikitarozkov/PycharmProjects/tax_dom/.venv` does not match the project environment path `.venv` and will be ignored; use `--active` to target the active environment instead
/private/tmp/claude-501/s/854299034097/scratchpad/copy/src/tax_dom/__init__.py
== baseline 
  139 passed in 7.53s warning: `VIRTUAL_ENV=/Users/nikitarozkov/PycharmProjects/tax_dom/.venv` does not match the project environment path `.venv` and will be ignored; use `--active` to target the active environment instead

== no FOR UPDATE 
  FAILED tests/payments/test_concurrency.py::test_simultaneous_requests_cannot_spend_the_same_money
  FAILED tests/payments/test_concurrency.py::test_firms_are_locked_in_id_order_whoever_pays
  FAILED tests/payments/test_concurrency.py::test_firms_paying_each_other_do_not_deadlock
  FAILED tests/payments/test_idempotency.py::test_parallel_duplicates_are_applied_once
  4 failed, 135 passed in 24.13s 
== lookup before lock 
  FAILED tests/payments/test_idempotency.py::test_parallel_duplicates_are_applied_once
  1 failed, 138 passed in 5.32s 
== lookup after settle 
  FAILED tests/payments/test_idempotency.py::test_repeat_returns_first_result_and_moves_no_money
  FAILED tests/payments/test_idempotency.py::test_parallel_duplicates_are_applied_once
  2 failed, 137 passed in 5.48s 
== replay: no ORDER BY position 
  139 passed in 5.57s 
== replay: ORDER BY position DESC 
  FAILED tests/payments/test_idempotency.py::test_repeat_returns_first_result_and_moves_no_money
  FAILED tests/payments/test_idempotency.py::test_parallel_duplicates_are_applied_once
  2 failed, 137 passed in 5.57s 
== lookup ignores payer 
  FAILED tests/payments/test_idempotency.py::test_firms_can_use_the_same_key - ...
  1 failed, 138 passed in 5.48s 
== replay ignores hash 
  FAILED tests/payments/test_idempotency.py::test_key_reused_for_different_request_is_denied
  1 failed, 138 passed in 5.69s 
== no pattern 
  FAILED tests/payments/test_idempotency.py::test_invalid_key_is_rejected[tab\tinside]
  1 failed, 138 passed in 5.53s 
== no max_length 
  FAILED tests/payments/test_idempotency.py::test_invalid_key_is_rejected[key1]
  1 failed, 138 passed in 5.57s
Shell cwd was reset to /Users/nikitarozkov/PycharmProjects/tax_dom
```

</details>

<details><summary>Tool result</summary>

```
[(b'idempotency-key', b'a'), (b'idempotency-key', b'b')] 200 "a"
[(b'idempotency-key', b'\xc3\xa9')] 422 {"detail":[{"type":"string_pattern_mismatch","loc":["header","idempotency-key"],"msg":"String should match pattern '^[\\
[(b'idempotency-key', b'a\n')] 422 {"detail":[{"type":"string_pattern_mismatch","loc":["header","idempotency-key"],"msg":"String should match pattern '^[\\
[(b'idempotency-key', b'')] 422 {"detail":[{"type":"string_too_short","loc":["header","idempotency-key"],"msg":"String should have at least 1 character"
```

</details>

## Claude · 20:56:16

## Ревью `feat/idempotency-key`

**Вердикт: ветку можно сливать после одной правки в README (п. 1).** Ошибок в логике денег, блокировок и транзакций я не нашёл. Остальные замечания мелкие, код и ветку я не менял.

### Стоит исправить до слияния

**1. В README нет допущений о ключе идемпотентности.** CLAUDE.md требует записывать допущения в ветке этапа, а формат и срок действия ключа описаны только в самом CLAUDE.md. В раздел `Assumptions` нужно добавить:
- ключ состоит из 1–255 печатных ASCII-символов, иначе 422;
- ключ действует бессрочно и уникален в пределах фирмы;
- запросы сравниваются по смыслу: `"300"` и `"300.00"` равны, порядок платежей важен.

Про бессрочное действие проверяющий, скорее всего, спросит, поэтому лучше сразу назвать это осознанным решением. Срок действия ключей можно упомянуть в `Possible improvements`.

### Мелочи, на ваше усмотрение

**2. Пустой ключ молча отключает защиту** (`src/tax_dom/payments/service.py`, `create()`). Из-за условия `if idempotency_key` сервис принимает `""` за отсутствие ключа. Через API такое не пройдёт: там `min_length=1`. Но `is not None` точнее, и тогда пустой ключ отклонил бы `CHECK` в БД.

**3. Два заголовка `Idempotency-Key` в одном запросе.** Сервис молча берёт первый. Чинить не обязательно: это ошибка клиента.

**4. Сортировку при повторе тесты защищают не полностью.** Если убрать `ORDER BY position` в `find_applied`, все 139 тестов проходят: Postgres и так отдаёт строки в порядке вставки. Обратный порядок (`DESC`) тесты ловят. Код верный, а надёжный тест вышел бы искусственным, я бы его не добавлял.

**5. Список сессий для сдачи.** Это ревью идёт в новой сессии, `9c1f97b5-adb1-4b16-93f7-60764813b61d`. Её нужно дописать в раздел CLAUDE.md о логах.

### Что проверено

- **Проверки:** `ruff`, `pyright` и `mypy` без ошибок, `pytest` — 139 тестов прошли.
- **Порядок действий:** ключ ищется после блокировки и до `settle()`. Поиск идёт отдельным запросом, поэтому при `READ COMMITTED` он видит только что завершённый дубль.
- **Транзакция:** при повторе она завершается до выхода из хендлера, пул не встанет.
- **Доступ:** 403 приходит до поиска ключа, поэтому чужой результат по ключу не получить.
- **Архитектура:** core не импортирует SQLAlchemy и FastAPI, правила лежат в `domain.py`, SQL — в `infra/`.
- **Схема:** новая миграция не нужна, колонки, `UNIQUE` и `CHECK` уже есть.

Я также намеренно ломал код в отдельной копии:

| Поломка | Тесты |
|---|---|
| Убран `FOR UPDATE` | падают (4) |
| Поиск ключа до блокировки | падают (1) |
| Поиск ключа после `settle()` | падают (2) |
| Поиск ключа без учёта плательщика | падают (1) |
| Хеш запроса не сравнивается | падают (1) |
| Убран `pattern` / убран `max_length` | падают (по 1) |
| Обратный порядок платежей при повторе | падают (2) |
| Убран `ORDER BY position` | **проходят** (п. 4) |

## User · 21:01:49

Проведи ревью ветки feat/run-with-docker относительно main по правилам из CLAUDE.md. Подними сервис по README.

### Tool call: Bash · Show branch state and non-test diff · 21:01:51

```shell
cd /Users/nikitarozkov/PycharmProjects/tax_dom; git status -sb; git branch -a; git log --oneline main..feat/run-with-docker; git diff --stat main...feat/run-with-docker; git diff main...feat/run-with-docker -- . ':!uv.lock' ':!tests'
```

### Tool call: Bash · Show tests diff, README and configuration · 21:01:52

```shell
cd /Users/nikitarozkov/PycharmProjects/tax_dom; git diff main...feat/run-with-docker -- tests; git show feat/run-with-docker:README.md; git show feat/run-with-docker:src/tax_dom/shared/settings.py; git show feat/run-with-docker:migrations/env.py; git show feat/run-with-docker:pyproject.toml; git show feat/run-with-docker:.gitignore
```

### Tool call: Bash · Inspect existing Docker state and used ports · 21:01:53

```shell
docker version --format '{{.Server.Version}}'; docker compose version; docker ps -a --format '{{.Names}} {{.Image}} {{.Status}} {{.Ports}}'; docker volume ls; docker compose ls -a; lsof -nP -iTCP:8000 -iTCP:5432 -sTCP:LISTEN
```

<details><summary>Tool result</summary>

````
## feat/run-with-docker
  feat/api-key-auth
  feat/app-skeleton
  feat/bulk-payment-endpoint
  feat/database-schema
  feat/idempotency-key
  feat/payment-domain-rules
* feat/run-with-docker
  main
  test/concurrency
  test/split-unit-and-integration
d1a74b1 docs: explain how to run and test the service
b0c4752 chore: run checks and tests in GitHub Actions
3253406 feat: run the service with Docker Compose
ee407fa feat: add a command that creates the demo firms
5574f0c feat: add a health check
 .dockerignore                           |   7 +++
 .github/workflows/ci.yml                |  34 ++++++++++
 CLAUDE.md                               |  12 +++-
 Dockerfile                              |  22 +++++++
 README.md                               |  67 +++++++++++++++++++-
 compose.yaml                            |  52 ++++++++++++++++
 src/tax_dom/main.py                     |   2 +
 src/tax_dom/seed.py                     | 107 ++++++++++++++++++++++++++++++++
 src/tax_dom/shared/health.py            |  36 +++++++++++
 tests/integration/shared/test_health.py |  23 +++++++
 tests/integration/test_seed.py          |  46 ++++++++++++++
 11 files changed, 404 insertions(+), 4 deletions(-)
diff --git a/.dockerignore b/.dockerignore
new file mode 100644
index 0000000..04199e9
--- /dev/null
+++ b/.dockerignore
@@ -0,0 +1,7 @@
+*
+!pyproject.toml
+!uv.lock
+!README.md
+!src
+!migrations
+**/__pycache__
diff --git a/.github/workflows/ci.yml b/.github/workflows/ci.yml
new file mode 100644
index 0000000..b9f6e1f
--- /dev/null
+++ b/.github/workflows/ci.yml
@@ -0,0 +1,34 @@
+name: CI
+
+on:
+  push:
+  pull_request:
+
+permissions:
+  contents: read
+
+jobs:
+  check:
+    runs-on: ubuntu-latest
+    timeout-minutes: 10
+    strategy:
+      fail-fast: false
+      matrix:
+        include:
+          - name: lint
+            run: uv run ruff check . && uv run ruff format --check .
+          - name: types
+            run: uv run pyright && uv run mypy
+          - name: unit tests
+            run: uv run pytest tests/unit
+          - name: integration tests
+            run: uv run pytest tests/integration
+    name: ${{ matrix.name }}
+    steps:
+      - uses: actions/checkout@v7
+      # Pinned by commit: the action has no moving major tag.
+      - uses: astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951 # v10.4.2
+        with:
+          version: "0.13.10"
+      - run: uv sync --locked
+      - run: ${{ matrix.run }}
diff --git a/CLAUDE.md b/CLAUDE.md
index cc6d0f7..3eb2445 100644
--- a/CLAUDE.md
+++ b/CLAUDE.md
@@ -165,7 +165,8 @@ Python 3.14, `uv`, src-layout (`src/tax_dom/`). Модульная гексаг
 - `docker compose up` поднимает Postgres, один раз применяет миграции, создаёт демо-данные
   и стартует API.
   Миграции — отдельный шаг, а не старт приложения: инстансов несколько.
-- Сид трёх фирм и демо-ключей — отдельная команда, compose вызывает её сам. Повторный
+- Миграции и сид выполняет одноразовый сервис `setup`, API ждёт его завершения.
+- Сид трёх фирм и демо-ключей — `python -m tax_dom.seed`, compose вызывает его сам. Повторный
   запуск не сбрасывает балансы.
 - GitHub Actions на каждый push: `ruff`, `pyright`, `mypy`, `pytest`.
 
@@ -189,8 +190,8 @@ SQLAlchemy: вторая повторяет весь SQL.
 | 5 | `POST /bulk-payments`: блокировки, транзакция, 201/422/503, лог исхода | `feat/bulk-payment-endpoint` | готово |
 | 6 | Тесты конкуренции | `test/concurrency` | готово |
 | 7 | API-ключ | `feat/api-key-auth` | готово |
-| 8 | Идемпотентность | `feat/idempotency-key` | на ревью |
-| 9 | `/health`, Docker Compose, сид, GitHub Actions | — | |
+| 8 | Идемпотентность; разделение тестов на unit и integration | `feat/idempotency-key`, `test/split-unit-and-integration` | готово |
+| 9 | `/health`, Docker Compose, сид, GitHub Actions | `feat/run-with-docker` | на ревью |
 | 10 | README: решение, запуск, проверка | `main` | |
 | 11 | Экспорт AI-логов | `main` | |
 
@@ -257,6 +258,9 @@ SQLAlchemy: вторая повторяет весь SQL.
   реализация. Сессию `613ec6a5-…` **не** прикладываем: она о другом.
 - `6ac55f0e-8fdf-45ba-851a-b5c7d83aeb79.jsonl` — ревью веток и правки по нему.
 - `9c1f97b5-adb1-4b16-93f7-60764813b61d.jsonl` — ревью этапа 8.
+- `2fc1a5c3-81eb-4ef7-8d35-f93a2c501cec.jsonl`,
+  `4a4a1aa7-bd99-4613-a17e-42aaad915383.jsonl`,
+  `0e4be573-2024-41be-9ff9-c82df2bc3d2f.jsonl` — добавлены по решению пользователя.
 
 Репозиторий для сдачи — приватный, с доступом для TaxDome: в логах есть личные данные.
 
@@ -352,6 +356,8 @@ src/tax_dom/
     db.py                   # engine, sessionmaker, Base, naming convention
     dependencies.py         # get_session (yield), get_settings
     settings.py             # pydantic-settings Settings
+    health.py               # GET /health
+  seed.py                   # demo firms and keys: python -m tax_dom.seed
   main.py                   # create_app(): lifespan, routers, exception handlers
 migrations/                 # Alembic
 tests/
diff --git a/Dockerfile b/Dockerfile
new file mode 100644
index 0000000..8ae7292
--- /dev/null
+++ b/Dockerfile
@@ -0,0 +1,22 @@
+FROM python:3.14-slim AS build
+COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /bin/uv
+WORKDIR /app
+ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never
+# Dependencies first: they change less often than the code, so this layer stays cached.
+COPY pyproject.toml uv.lock ./
+RUN uv sync --locked --no-dev --no-install-project
+COPY README.md ./
+COPY src ./src
+RUN uv sync --locked --no-dev --no-editable
+
+FROM python:3.14-slim
+WORKDIR /app
+RUN useradd --system app
+COPY --from=build /app/.venv ./.venv
+# Alembic reads its configuration from pyproject.toml.
+COPY pyproject.toml ./
+COPY migrations ./migrations
+ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
+USER app
+EXPOSE 8000
+CMD ["uvicorn", "--factory", "tax_dom.main:create_app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]
diff --git a/README.md b/README.md
index 58d1957..92f5db0 100644
--- a/README.md
+++ b/README.md
@@ -13,7 +13,72 @@ payment is applied, or none is.
 > - [x] Concurrency tests
 > - [x] API keys
 > - [x] Idempotency key
-> - [ ] Docker Compose, demo data, health check, CI
+> - [x] Docker Compose, demo data, health check, CI
+
+## Run
+
+You need Docker. This starts PostgreSQL, applies the migrations, adds the three firms of the brief
+and starts the API with two worker processes:
+
+```shell
+docker compose up --build
+```
+
+Then send the sample request of the brief. The only addition is the `X-API-Key` header:
+
+```shell
+curl -i http://localhost:8000/bulk-payments \
+  -H 'Content-Type: application/json' \
+  -H 'X-API-Key: demo-key-pinecrest' \
+  -d '{
+    "payer_firm_uuid": "3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41",
+    "payments": [
+      {
+        "amount": "6250",
+        "payee_firm_uuid": "e5f18b3c-2a9d-4c07-8e6b-1d4a7f9c3b25",
+        "description": "Overflow returns, August 2026"
+      },
+      {
+        "amount": "5800.5",
+        "payee_firm_uuid": "e5f18b3c-2a9d-4c07-8e6b-1d4a7f9c3b25",
+        "description": "Amended returns, August 2026"
+      },
+      {
+        "amount": "1200.75",
+        "payee_firm_uuid": "8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10",
+        "description": "Bookkeeping cleanup, 3 clients"
+      }
+    ]
+  }'
+```
+
+Check the balances:
+
+```shell
+docker compose exec db psql -U tax_dom -c 'SELECT name, balance_cents FROM firms ORDER BY id'
+```
+
+| Firm | API key |
+|---|---|
+| Pinecrest CPA Group | `demo-key-pinecrest` |
+| Lopez Bookkeeping | `demo-key-lopez` |
+| Nair Tax Services | `demo-key-nair` |
+
+- The API documentation is at <http://localhost:8000/docs>.
+- If port 8000 is taken: `API_PORT=8080 docker compose up --build`.
+- Balances survive a restart. `docker compose down -v` deletes the data and starts afresh.
+
+## Tests
+
+You need [uv](https://docs.astral.sh/uv/), and Docker for the integration tests, which start their
+own PostgreSQL:
+
+```shell
+uv run pytest tests/unit
+uv run pytest tests/integration
+```
+
+CI runs both, together with `ruff`, `pyright` and `mypy`, on every push.
 
 ## Approach
 
diff --git a/compose.yaml b/compose.yaml
new file mode 100644
index 0000000..8e8f91b
--- /dev/null
+++ b/compose.yaml
@@ -0,0 +1,52 @@
+# Local demo: the credentials here are not secrets.
+x-app: &app
+  build: .
+  image: tax-dom
+  environment:
+    DATABASE_URL: postgresql+psycopg://tax_dom:tax_dom@db:5432/tax_dom
+
+services:
+  db:
+    image: postgres:17-alpine
+    environment:
+      POSTGRES_USER: tax_dom
+      POSTGRES_PASSWORD: tax_dom
+      POSTGRES_DB: tax_dom
+    volumes:
+      - db-data:/var/lib/postgresql/data
+    healthcheck:
+      # Over TCP: during initialisation PostgreSQL listens only on the local socket.
+      test: ["CMD", "pg_isready", "-h", "127.0.0.1", "-U", "tax_dom"]
+      interval: 1s
+      timeout: 3s
+      retries: 30
+
+  # Runs once and exits. Not part of the API startup: several instances would migrate at once.
+  setup:
+    <<: *app
+    command: ["sh", "-c", "alembic upgrade head && python -m tax_dom.seed"]
+    depends_on:
+      db:
+        condition: service_healthy
+
+  api:
+    <<: *app
+    ports:
+      - "127.0.0.1:${API_PORT:-8000}:8000"
+    depends_on:
+      setup:
+        condition: service_completed_successfully
+    healthcheck:
+      test:
+        - CMD
+        - python
+        - -c
+        - "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"
+      interval: 5s
+      timeout: 5s
+      retries: 5
+      start_period: 10s
+      start_interval: 1s
+
+volumes:
+  db-data:
diff --git a/src/tax_dom/main.py b/src/tax_dom/main.py
index e680c95..09ab611 100644
--- a/src/tax_dom/main.py
+++ b/src/tax_dom/main.py
@@ -9,6 +9,7 @@ from sqlalchemy.orm import sessionmaker
 from tax_dom.payments.api import router as payments_router
 from tax_dom.shared.db import build_engine
 from tax_dom.shared.error_handlers import register_error_handlers
+from tax_dom.shared.health import router as health_router
 from tax_dom.shared.settings import Settings, get_settings
 
 
@@ -37,4 +38,5 @@ def create_app(settings: Settings | None = None) -> FastAPI:
     app = FastAPI(title="Firm Payments", version="0.1.0", lifespan=lifespan)
     register_error_handlers(app)
     app.include_router(payments_router)
+    app.include_router(health_router)
     return app
diff --git a/src/tax_dom/seed.py b/src/tax_dom/seed.py
new file mode 100644
index 0000000..f064b91
--- /dev/null
+++ b/src/tax_dom/seed.py
@@ -0,0 +1,107 @@
+"""Fill the database with the firms of the brief: ``python -m tax_dom.seed``.
+
+For local runs only: the API keys below are public.
+"""
+
+import logging
+from dataclasses import dataclass
+
+from sqlalchemy import func, select
+from sqlalchemy.dialects.postgresql import insert
+from sqlalchemy.orm import Session
+
+from tax_dom.auth.api_keys import hash_api_key
+from tax_dom.auth.orm import ApiKeyRow
+from tax_dom.payments.infra.orm import FirmRow
+from tax_dom.shared.db import build_engine
+from tax_dom.shared.settings import get_settings
+
+logger = logging.getLogger(__name__)
+
+
+@dataclass(frozen=True, slots=True)
+class DemoFirm:
+    id: int
+    name: str
+    balance_cents: int
+    uuid: str
+    api_key: str
+
+
+DEMO_FIRMS = (
+    DemoFirm(
+        id=1,
+        name="Pinecrest CPA Group",
+        balance_cents=5_000_000,
+        uuid="3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41",
+        api_key="demo-key-pinecrest",
+    ),
+    DemoFirm(
+        id=2,
+        name="Lopez Bookkeeping",
+        balance_cents=50_000,
+        uuid="8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10",
+        api_key="demo-key-lopez",
+    ),
+    DemoFirm(
+        id=3,
+        name="Nair Tax Services",
+        balance_cents=200_000,
+        uuid="e5f18b3c-2a9d-4c07-8e6b-1d4a7f9c3b25",
+        api_key="demo-key-nair",
+    ),
+)
+
+
+def seed(session: Session) -> None:
+    """Add the demo firms that are missing; existing ones keep their balances."""
+    with session.begin():
+        session.execute(
+            insert(FirmRow)
+            .values(
+                [
+                    {
+                        "id": firm.id,
+                        "name": firm.name,
+                        "balance_cents": firm.balance_cents,
+                        "uuid": firm.uuid,
+                    }
+                    for firm in DEMO_FIRMS
+                ]
+            )
+            .on_conflict_do_nothing()
+        )
+        session.execute(
+            insert(ApiKeyRow)
+            .values(
+                [
+                    {"firm_id": firm.id, "key_hash": hash_api_key(firm.api_key)}
+                    for firm in DEMO_FIRMS
+                ]
+            )
+            .on_conflict_do_nothing()
+        )
+        # Explicit ids do not advance the sequence: without this the next firm would get id 1.
+        session.execute(
+            select(
+                func.setval(
+                    func.pg_get_serial_sequence("firms", "id"),
+                    select(func.max(FirmRow.id)).scalar_subquery(),
+                )
+            )
+        )
+
+
+def main() -> None:
+    logging.basicConfig(level=logging.INFO)
+    engine = build_engine(get_settings())
+    try:
+        with Session(engine) as session:
+            seed(session)
+    finally:
+        engine.dispose()
+    logger.info("demo firms are ready")
+
+
+if __name__ == "__main__":
+    main()
diff --git a/src/tax_dom/shared/health.py b/src/tax_dom/shared/health.py
new file mode 100644
index 0000000..f67d1cd
--- /dev/null
+++ b/src/tax_dom/shared/health.py
@@ -0,0 +1,36 @@
+from http import HTTPStatus
+
+from fastapi import APIRouter
+from pydantic import BaseModel, ConfigDict
+from sqlalchemy import text
+
+from tax_dom.shared.dependencies import SessionDep
+from tax_dom.shared.error_handlers import ErrorDTO
+
+router = APIRouter(tags=["health"])
+
+
+class HealthDTO(BaseModel):
+    model_config = ConfigDict(frozen=True, json_schema_extra={"example": {"status": "ok"}})
+
+    status: str
+
+
+@router.get(
+    "/health",
+    summary="Check that the instance can serve requests",
+    responses={
+        HTTPStatus.SERVICE_UNAVAILABLE: {
+            "model": ErrorDTO,
+            "description": "The database is busy or unavailable.",
+        }
+    },
+)
+def get_health(session: SessionDep) -> HealthDTO:
+    """Run a trivial query, so that a load balancer skips an instance without a database.
+
+    Needs no API key. Answers **503** if the database does not respond.
+    """
+    with session.begin():
+        session.execute(text("SELECT 1"))
+    return HealthDTO(status="ok")
````

</details>

<details><summary>Tool result</summary>

````
diff --git a/tests/integration/shared/test_health.py b/tests/integration/shared/test_health.py
new file mode 100644
index 0000000..eb1afec
--- /dev/null
+++ b/tests/integration/shared/test_health.py
@@ -0,0 +1,23 @@
+from fastapi.testclient import TestClient
+
+from tax_dom.main import create_app
+from tax_dom.shared.settings import Settings
+
+
+def test_health_with_database_returns_200_without_api_key(settings: Settings) -> None:
+    with TestClient(create_app(settings)) as client:
+        response = client.get("/health")
+
+    assert response.status_code == 200
+    assert response.json() == {"status": "ok"}
+
+
+def test_health_without_database_returns_503() -> None:
+    settings = Settings.model_validate(
+        {"database_url": "postgresql+psycopg://user:pw@127.0.0.1:1/app"}
+    )
+
+    with TestClient(create_app(settings)) as client:
+        response = client.get("/health")
+
+    assert response.status_code == 503
diff --git a/tests/integration/test_seed.py b/tests/integration/test_seed.py
new file mode 100644
index 0000000..44758c4
--- /dev/null
+++ b/tests/integration/test_seed.py
@@ -0,0 +1,46 @@
+from uuid import UUID
+
+from sqlalchemy import Engine, text
+from sqlalchemy.orm import Session
+
+from tax_dom.auth.api_keys import find_firm_by_api_key
+from tax_dom.seed import DEMO_FIRMS, seed
+from tests.integration.helpers import count_rows, read_balances
+from tests.sample import BALANCES, LOPEZ
+
+
+def test_seed_creates_firms_of_the_brief_with_api_keys(engine: Engine) -> None:
+    with Session(engine) as session:
+        seed(session)
+        owners = [find_firm_by_api_key(session, firm.api_key) for firm in DEMO_FIRMS]
+
+    assert read_balances(engine) == BALANCES
+    assert owners == [UUID(firm.uuid) for firm in DEMO_FIRMS]
+
+
+def test_repeated_seed_keeps_changed_balances(engine: Engine) -> None:
+    with Session(engine) as session:
+        seed(session)
+        with session.begin():
+            session.execute(
+                text("UPDATE firms SET balance_cents = 1 WHERE uuid = :uuid"), {"uuid": LOPEZ}
+            )
+        seed(session)
+
+    assert read_balances(engine) == BALANCES | {LOPEZ: 1}
+    assert count_rows(engine, "api_keys") == 3
+
+
+def test_firm_added_after_seed_gets_a_free_id(engine: Engine) -> None:
+    with Session(engine) as session:
+        seed(session)
+
+    with engine.begin() as connection:
+        firm_id = connection.execute(
+            text(
+                "INSERT INTO firms (name, balance_cents, uuid) "
+                "VALUES ('New', 0, '00000000-0000-4000-8000-000000000000') RETURNING id"
+            )
+        ).scalar_one()
+
+    assert firm_id == 4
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
> - [x] Docker Compose, demo data, health check, CI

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

CI runs both, together with `ruff`, `pyright` and `mypy`, on every push.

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
from functools import lru_cache
from typing import Annotated

from pydantic import Field, PositiveInt, UrlConstraints
from pydantic.networks import PostgresDsn
from pydantic_settings import BaseSettings, SettingsConfigDict

# SQLAlchemy maps a bare "postgresql://" to psycopg2, which is not installed.
type PsycopgDsn = Annotated[PostgresDsn, UrlConstraints(allowed_schemes=["postgresql+psycopg"])]


class Settings(BaseSettings):
    """Process configuration, read from environment variables and validated at startup."""

    # The database URL carries a password: keep it out of validation errors.
    model_config = SettingsConfigDict(frozen=True, hide_input_in_errors=True)

    database_url: PsycopgDsn = Field(repr=False)

    # Per worker process: instances * workers * (pool_size + max_overflow) must stay
    # below max_connections of the database.
    db_pool_size: PositiveInt = 10
    db_max_overflow: Annotated[int, Field(ge=0)] = 0
    db_pool_timeout_seconds: PositiveInt = 5
    db_connect_timeout_seconds: PositiveInt = 5

    # Zero would disable a timeout in PostgreSQL, hence the positive types.
    db_lock_timeout_ms: PositiveInt = 2_000
    db_statement_timeout_ms: PositiveInt = 5_000
    db_idle_in_transaction_timeout_ms: PositiveInt = 10_000


@lru_cache
def get_settings() -> Settings:
    return Settings.model_validate({})
"""Alembic entry point; online migrations only."""

from alembic import context
from sqlalchemy import NullPool, create_engine

# Imported for their side effect: they register the tables in Base.metadata.
import tax_dom.auth.orm  # pyright: ignore[reportUnusedImport]
import tax_dom.payments.infra.orm  # noqa: F401  # pyright: ignore[reportUnusedImport]
from tax_dom.shared.db import Base
from tax_dom.shared.settings import get_settings


def run_migrations() -> None:
    # Tests pass the URL explicitly. The engine is separate from the application one, whose
    # statement timeout is too short for migrations.
    url: str = context.config.attributes.get("database_url") or str(get_settings().database_url)
    engine = create_engine(url, poolclass=NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()


run_migrations()
[project]
name = "tax-dom"
version = "0.1.0"
description = "Bulk payments between accounting firms"
readme = "README.md"
authors = [
    { name = "ronikita9807", email = "48828672+ronikita9807@users.noreply.github.com" }
]
requires-python = ">=3.14,<3.15"
dependencies = [
    "alembic>=1.20.1",
    "fastapi>=0.168.4",
    "psycopg[binary]>=3.3.10",
    "pydantic-settings>=2.16.4",
    "sqlalchemy>=2.1.10",
    "uvicorn>=0.58.0",
]

[build-system]
requires = ["uv_build>=0.13.10,<0.14.0"]
build-backend = "uv_build"

[dependency-groups]
dev = [
    "httpx2>=2.18.1",
    "mypy>=2.5.0",
    "pyright>=1.1.414",
    "pytest>=9.2.0",
    "ruff>=0.17.8",
    "testcontainers[postgres]>=4.15.0",
]

[tool.ruff]
target-version = "py314"
line-length = 100
src = ["src", "tests"]

[tool.ruff.lint]
select = ["E", "W", "F", "I", "B", "UP", "SIM", "RUF", "ASYNC", "PT", "N"]

[tool.pyright]
pythonVersion = "3.14"
include = ["src", "tests", "migrations"]
typeCheckingMode = "strict"

[tool.mypy]
python_version = "3.14"
strict = true
files = ["src", "tests", "migrations"]

[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "-ra --strict-markers"

[tool.alembic]
script_location = "%(here)s/migrations"
# Python
__pycache__/
*.py[cod]
.venv/
build/
dist/

# Tool caches
.mypy_cache/
.pytest_cache/
.ruff_cache/

# Secrets and local configuration
.env
.env.*
!.env.example

# IDE and OS
.idea/
.DS_Store

# Challenge brief: TaxDome material, not ours to redistribute
*.pdf
````

</details>

<details><summary>Tool result (error)</summary>

```
Exit code 1
27.4.0
Docker Compose version v2.31.0-desktop.2
[redacted]-app-1 [redacted]-app Exited (0) 2 weeks ago 
[redacted]-migrate-1 [redacted]-migrate Exited (0) 2 weeks ago 
[redacted]-postgres-1 postgres:17-alpine Up 2 weeks (healthy) 127.0.0.1:5432->5432/tcp
[redacted]-api-1 [redacted]:local Exited (0) 2 weeks ago 
[redacted]-migrate-1 [redacted]:local Exited (0) 3 weeks ago 
[redacted]-db-1 pgvector/pgvector:pg17 Exited (0) 2 weeks ago 
[redacted]-api-1 [redacted]-api Exited (0) 4 weeks ago 
[redacted]-migrate-1 [redacted]-migrate Exited (0) 4 weeks ago 
[redacted]-db-1 pgvector/pgvector:0.8.2-pg17 Exited (0) 2 weeks ago 
[redacted]-db postgres:18 Exited (0) 3 weeks ago 
[redacted]-db postgres:18 Exited (0) 6 months ago 
[redacted]-1 [redacted] Exited (1) 4 months ago 
[redacted]-1 [redacted] Exited (1) 4 months ago 
[redacted]-1 [redacted] Exited (1) 4 months ago 
[redacted]-1 eoranged/rq-dashboard Exited (137) 4 months ago 
[redacted]-1 redis:7-alpine Exited (0) 3 months ago 
[redacted]-1 postgres:15-alpine Exited (0) 3 months ago 
DRIVER    VOLUME NAME
local     2aa94f692174df2c1181bd08ad9dbb3ba7c088e151d00c83a469d6e894db838b
local     3c0b452771542b5e6d88fceeff0b319f385aeb29ed814d685a5a19093aec6b75
local     4a734184f22106447f94a716957a4dff10f90b0bf40013823fe2c2ce3daf08b1
local     4e306531a4cad68292c7621877f2bb058355ca9ab9973b01679c1f0872150646
local     5fd042632cffe6f70b823745b524d0425dce6ebac676d9c207d150e415cfa860
local     7a9533051541a9f8cfdc4109c045d31520916efc84c6fb9658520c81da73f39e
local     9e563c8be15a9c0e6d533e9824351594dc853fa18ae829d51e98f37c20c20dfe
local     25be2f4111d462b4905bcb21f28a8d9e7fb9e0243d19579fe90a4acdbd6bc79a
local     44b7b07f0bbd39ea6dcf3acd432a8137809cb3bcf5c7f9ca315d9cd94fbb6bf4
local     0691df49352b8b892497612da21bc1d2e0199cf48e6f935dc819edebcc9244b6
local     719e36e1aa970fe44f88239c665dc06ae08fd974916b097f2fbdbc12d49e1a9f
local     813b955d5ec454849ee48d62343d818c05e471b82d39ca4248d39075fe0a5f94
local     901b87edf4800bfecf29fbebfc99473ac314b6ee489265fbbcc12c2b7f19c598
local     926cbfcf10481bfc6b71bfd3c9176669e7a75b07aa418c4d3549d5559348c9ec
local     5998d96b41a1f9c19e8febda83fba0cd8d024c50aab775ee5bdcfdc9d1f668b8
local     50636bcc52e7abdf68006c65962506d6e40cefcaf00fe71abdc42794abaa2ee0
local     5820122dcba2bf257049f3f963c127db15c006cc8d1e034e982d209ef459ec0f
local     6768463ab577aeb20c4ce3e292d29543ba180e4887c2102b506e13021739bd4e
local     a445f3891e917ac1a076678aff20f08d6d32b82b8bf99742b7de6ab62eabe25c
local     aa689fd7d2dd6c72b2dd5fbea388da0d33282d678e30fbcac125c443e37efbaa
local     [redacted]
local     [redacted]
local     [redacted]
local     [redacted]
local     [redacted]
local     b50571424eddd5bf599b9d2d6e61ddd9b43bc54dec186ff20467f1bd36b3cd5c
local     bfc0053110bb624264660340801155529a26cae2345c266b0abb35a06274ac7f
local     c5160179c2bf3ca0805d32163ed5033caa1a688c3e84bc8f55da3d4cd8aa6862
local     d727d000702daff36d06a51cf525c7f2bf601ad517ae7caae72bf655090c6f02
local     dd3a22fb01259a57515ab0055fd171325c8e1414dd31a30db042d52fd6542840
local     [redacted]
local     dfee0dc938b4e8dfb6354701e4d32cdc1399417604d307e2c10337c30f8055b7
local     [redacted]
local     [redacted]
local     e957342f80401f1b01781876e4595a1a0afed895adee037ee4e060533535ef5b
local     e83682228ecc3a2fdfaca19ca1837609d9ae42ad7c333d2da9874f9602caa21a
local     eae95f6add1ef4a6a4a0a3257b31e0986c1f7c9b94b6b3c9fbaf444d7de46a0e
local     ebf6a45e67a9241c49a0661e33df2c67a8182206b0985ba1e968de611dce4667
local     [redacted]
local     fe7948a9fd89b2a48b0a0182c7624d105305afcc52b6d3be4edea2f1eba7e7e1
local     [redacted]
local     [redacted]
local     [redacted]
local     [redacted]
local     [redacted]
local     [redacted]
local     [redacted]
local     [redacted]
local     [redacted]
local     [redacted]
local     [redacted]
local     [redacted]
local     [redacted]
local     [redacted]
local     [redacted]
local     [redacted]
local     [redacted]
local     [redacted]
local     [redacted]
local     [redacted]
local     [redacted]
NAME                     STATUS                  CONFIG FILES
[redacted]   exited(3)               /Users/nikitarozkov/PycharmProjects/[redacted]/docker-compose.yml
[redacted]          exited(3)               /Users/nikitarozkov/PycharmProjects/[redacted]/docker-compose.yml
[redacted]            exited(2), running(1)   /Users/nikitarozkov/PycharmProjects/[redacted]/docker-compose.yml
res                      exited(6)               /Users/nikitarozkov/[redacted]/docker-compose.yml
[redacted]          exited(1)               /Users/nikitarozkov/PycharmProjects/[redacted]/docker-compose.yml
COMMAND     PID         USER   FD   TYPE             DEVICE SIZE/OFF NODE NAME
com.docke 10446 nikitarozkov  177u  IPv4 0x6072cd0bc1e30c07      0t0  TCP 127.0.0.1:5432 (LISTEN)
```

</details>

### Tool call: Bash · Start the service exactly as the README says · 21:02:02

```shell
docker compose up --build
```

### Tool call: Bash · Wait for the API to become healthy and show logs · 21:02:04

```shell
cd /Users/nikitarozkov/PycharmProjects/tax_dom
for i in $(seq 100); do curl -fs -m 2 localhost:8000/health && break; sleep 1; done; echo " after ${i}s"; docker compose ps -a; docker compose logs --no-color setup api | tail -40; docker images tax-dom
```

### Tool call: Bash · Run linters, type checkers and both test suites in parallel · 21:02:06

```shell
cd /Users/nikitarozkov/PycharmProjects/tax_dom; T=/private/tmp/claude-501/s/854299034097/scratchpad
(uv run ruff check . && uv run ruff format --check .) >$T/l 2>&1 & uv run pyright >$T/p 2>&1 & uv run mypy >$T/m 2>&1 & uv run pytest -q tests/unit >$T/u 2>&1 & uv run pytest -q tests/integration >$T/i 2>&1 & uv lock --check >$T/k 2>&1 & wait
tail -n 6 $T/{l,p,m,u,i,k}; git status --short
```

### Tool call: Bash · Verify pinned action versions and list session logs · 21:02:07

```shell
git ls-remote --tags https://github.com/astral-sh/setup-uv 'v10.4.2*' ; git ls-remote --tags https://github.com/actions/checkout 'v7'; git ls-remote --tags https://github.com/astral-sh/uv '0.13.10'; ls ~/.claude/projects/-Users-nikitarozkov-PycharmProjects-tax-dom/
```

<details><summary>Tool result</summary>

```
Command running in background with ID: bmh11itos. Output is being written to: /private/tmp/claude-501/-Users-nikitarozkov-PycharmProjects-tax-dom/6ac55f0e-8fdf-45ba-851a-b5c7d83aeb79/tasks/bmh11itos.output. You will be notified when it completes — do not poll that file or sleep while waiting. Read the file only if the user asks for progress, or if you need a line it prints before you can go on, such as a server's ready line or port.
```

</details>

<details><summary>Tool result</summary>

```
{"status":"ok"} after 8s
NAME              IMAGE                COMMAND                  SERVICE   CREATED         STATUS                     PORTS
tax_dom-api-1     tax-dom              "uvicorn --factory t…"   api       6 seconds ago   Up 1 second (healthy)      127.0.0.1:8000->8000/tcp
tax_dom-db-1      postgres:17-alpine   "docker-entrypoint.s…"   db        6 seconds ago   Up 5 seconds (healthy)     5432/tcp
tax_dom-setup-1   tax-dom              "sh -c 'alembic upgr…"   setup     6 seconds ago   Exited (0) 2 seconds ago   
api-1  | INFO:     Uvicorn running on http://0.0.0.0:8000 (Press CTRL+C to quit)
api-1  | INFO:     Started parent process [1]
api-1  | INFO:     Started server process [8]
api-1  | INFO:     Waiting for application startup.
api-1  | INFO:     Started server process [9]
api-1  | INFO:     Waiting for application startup.
api-1  | INFO:     Application startup complete.
api-1  | INFO:     Application startup complete.
api-1  | INFO:     127.0.0.1:34414 - "GET /health HTTP/1.1" 200 OK
api-1  | INFO:     172.25.0.1:61854 - "GET /health HTTP/1.1" 200 OK
setup-1  | INFO:__main__:demo firms are ready
WARNING: This output is designed for human readability. For machine-readable output, please use --format.
IMAGE            ID             DISK USAGE   CONTENT SIZE   EXTRA
tax-dom:latest   ebaf9ad0b50b        213MB             0B
```

</details>

<details><summary>Tool result</summary>

```
==> /private/tmp/claude-501/s/854299034097/scratchpad/l <==
All checks passed!
59 files already formatted

==> /private/tmp/claude-501/s/854299034097/scratchpad/p <==
0 errors, 0 warnings, 0 informations

==> /private/tmp/claude-501/s/854299034097/scratchpad/m <==
Success: no issues found in 57 source files

==> /private/tmp/claude-501/s/854299034097/scratchpad/u <==
........................................................................ [ 88%]
.........                                                                [100%]
81 passed in 0.51s

==> /private/tmp/claude-501/s/854299034097/scratchpad/i <==
..................................................................       [100%]
66 passed in 6.60s

==> /private/tmp/claude-501/s/854299034097/scratchpad/k <==
Resolved 50 packages in 18ms
```

</details>

<details><summary>Tool result</summary>

```
36300bab3f61b84e19f32b6bd26b7897f3c7e951	refs/tags/v10.4.2
3d3c42e5aac5ba805825da76410c181273ba90b1	refs/tags/v7
e3e7c1eacb980339352a5ad69affcd3b6c206c92	refs/tags/0.13.10
0e4be573-2024-41be-9ff9-c82df2bc3d2f.jsonl
17d479f1-4dbb-4dd1-a229-4b64048c2e1b.jsonl
2fc1a5c3-81eb-4ef7-8d35-f93a2c501cec
2fc1a5c3-81eb-4ef7-8d35-f93a2c501cec.jsonl
4a4a1aa7-bd99-4613-a17e-42aaad915383.jsonl
613ec6a5-80c1-458e-a8a7-071314d524a5
613ec6a5-80c1-458e-a8a7-071314d524a5.jsonl
6ac55f0e-8fdf-45ba-851a-b5c7d83aeb79.jsonl
9c1f97b5-adb1-4b16-93f7-60764813b61d
9c1f97b5-adb1-4b16-93f7-60764813b61d.jsonl
memory
```

</details>

### Tool call: Bash · Run README commands and error scenarios against the service · 21:02:33

````shell
cd /Users/nikitarozkov/PycharmProjects/tax_dom; T=/private/tmp/claude-501/s/854299034097/scratchpad
python3 - <<'E' >$T/readme.sh
import re
b=re.findall(r"```shell\n(.*?)```",open("README.md").read(),re.S)
print(b[1]); print("echo"); print(b[2])
E
bash $T/readme.sh 2>/dev/null
P=3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41; L=8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10
req(){ curl -s -w ' [%{http_code}]\n' localhost:8000/bulk-payments -H 'Content-Type: application/json' "$@"; }
B="{\"payer_firm_uuid\":\"$P\",\"payments\":[{\"amount\":\"1\",\"payee_firm_uuid\":\"$L\",\"description\":\"x\"}]}"
K='X-API-Key: demo-key-pinecrest'
echo "-- idem x2"; req -H "$K" -H 'Idempotency-Key: k1' -d "$B"; req -H "$K" -H 'Idempotency-Key: k1' -d "$B"
echo "-- 401/403/422"; req -d "$B"; req -H 'X-API-Key: demo-key-lopez' -d "$B"; req -H "$K" -d "${B/\"1\"/\"99999999\"}"
echo "-- docs"; curl -s -o /dev/null -w '%{http_code}\n' localhost:8000/docs
echo "-- user"; docker compose exec -T api id
echo "-- rerun setup"; docker compose run --rm -T setup 2>&1 | tail -3
docker compose exec -T db psql -U tax_dom -c 'SELECT name, balance_cents FROM firms ORDER BY id' -c 'SELECT version_num FROM alembic_version'
docker compose logs --no-color api | grep -v health | tail -12
````

### Tool call: Bash · Probe the seed on a non-empty temporary database · 21:02:36

```shell
cd /Users/nikitarozkov/PycharmProjects/tax_dom
q(){ docker compose exec -T db psql -U tax_dom "$@"; }
q -qc 'CREATE DATABASE probe'
U='postgresql+psycopg://tax_dom:tax_dom@db:5432/probe'
docker compose run --rm -T --no-deps -e DATABASE_URL=$U setup alembic upgrade head 2>&1 | tail -2
q -d probe -qc "INSERT INTO firms(name,balance_cents,uuid) VALUES('Real firm',777,'11111111-1111-4111-8111-111111111111')"
docker compose run --rm -T --no-deps -e DATABASE_URL=$U setup python -m tax_dom.seed 2>&1 | tail -2
q -d probe -c 'SELECT f.id,f.name,k.id AS key_id FROM firms f LEFT JOIN api_keys k ON k.firm_id=f.id ORDER BY 1' -c "SELECT f.name AS owner_of_demo_key_pinecrest FROM api_keys k JOIN firms f ON f.id=k.firm_id WHERE key_hash=encode(sha256('demo-key-pinecrest'),'hex')"
q -qc 'DROP DATABASE probe'
```

<details><summary>Tool result</summary>

```
HTTP/1.1 201 Created
date: Tue, 22 Dec 2026 21:02:35 GMT
server: uvicorn
content-length: 540
content-type: application/json

{"id":1,"created_at":"2026-12-22T21:02:36.611407Z","payer_firm_uuid":"3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41","total_amount":"13251.25","payments":[{"id":1,"payee_firm_uuid":"e5f18b3c-2a9d-4c07-8e6b-1d4a7f9c3b25","amount":"6250.00","description":"Overflow returns, August 2026"},{"id":2,"payee_firm_uuid":"e5f18b3c-2a9d-4c07-8e6b-1d4a7f9c3b25","amount":"5800.50","description":"Amended returns, August 2026"},{"id":3,"payee_firm_uuid":"8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10","amount":"1200.75","description":"Bookkeeping cleanup, 3 clients"}]}
        name         | balance_cents 
---------------------+---------------
 Pinecrest CPA Group |       3674875
 Lopez Bookkeeping   |        170075
 Nair Tax Services   |       1405050
(3 rows)

-- idem x2
{"id":2,"created_at":"2026-12-22T21:02:36.737386Z","payer_firm_uuid":"3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41","total_amount":"1.00","payments":[{"id":4,"payee_firm_uuid":"8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10","amount":"1.00","description":"x"}]} [201]
{"id":2,"created_at":"2026-12-22T21:02:36.737386Z","payer_firm_uuid":"3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41","total_amount":"1.00","payments":[{"id":4,"payee_firm_uuid":"8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10","amount":"1.00","description":"x"}]} [201]
-- 401/403/422
{"error_code":"invalid_api_key","message":"The X-API-Key header is missing or unknown.","details":{}} [401]
{"error_code":"payer_is_not_caller","message":"A firm can only pay from its own balance.","details":{}} [403]
{"error_code":"insufficient_funds","message":"The balance does not cover all payments of the request.","details":{"required_amount":"99999999.00"}} [422]
-- docs
200
-- user
uid=999(app) gid=999(app) groups=999(app)
-- rerun setup
 Container tax_dom-db-1  Running
INFO:__main__:demo firms are ready
        name         | balance_cents 
---------------------+---------------
 Pinecrest CPA Group |       3674775
 Lopez Bookkeeping   |        170175
 Nair Tax Services   |       1405050
(3 rows)

 version_num 
-------------
 0002
(1 row)

api-1  | 2026-12-22 21:02:36,614 INFO tax_dom.payments.service bulk payment applied id=1 payer=3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41 payments=3 total=13251.25
api-1  | INFO:     172.25.0.1:61742 - "POST /bulk-payments HTTP/1.1" 201 Created
api-1  | 2026-12-22 21:02:36,739 INFO tax_dom.payments.service bulk payment applied id=2 payer=3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41 payments=1 total=1.00
api-1  | INFO:     172.25.0.1:61746 - "POST /bulk-payments HTTP/1.1" 201 Created
api-1  | 2026-12-22 21:02:36,757 INFO tax_dom.payments.service bulk payment repeated id=2 payer=3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41 payments=1 total=1.00
api-1  | INFO:     172.25.0.1:61754 - "POST /bulk-payments HTTP/1.1" 201 Created
api-1  | INFO:     172.25.0.1:61760 - "POST /bulk-payments HTTP/1.1" 401 Unauthorized
api-1  | 2026-12-22 21:02:36,786 INFO tax_dom.payments.service bulk payment denied error_code=payer_is_not_caller caller=8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10 payer=3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41 payments=1 total=1.00
api-1  | INFO:     172.25.0.1:61772 - "POST /bulk-payments HTTP/1.1" 403 Forbidden
api-1  | 2026-12-22 21:02:36,802 INFO tax_dom.payments.service bulk payment denied error_code=insufficient_funds payer=3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41 payments=1 total=99999999.00
api-1  | INFO:     172.25.0.1:61776 - "POST /bulk-payments HTTP/1.1" 422 Unprocessable Content
api-1  | INFO:     172.25.0.1:61778 - "GET /docs HTTP/1.1" 200 OK
```

</details>

<details><summary>Tool result</summary>

```
INFO:__main__:demo firms are ready
 id |       name        | key_id 
----+-------------------+--------
  1 | Real firm         |      1
  2 | Lopez Bookkeeping |      2
  3 | Nair Tax Services |      3
(3 rows)

 owner_of_demo_key_pinecrest 
-----------------------------
 Real firm
(1 row)
```

</details>

### Tool call: Bash · Test health under load, outages and restarts in a separate project · 21:02:51

```shell
cd /Users/nikitarozkov/PycharmProjects/tax_dom; export API_PORT=8080; C="docker compose -p taxdom-review"
$C up -d --wait 2>&1 | tail -4; echo "up --wait exit=${pipestatus[1]:-${PIPESTATUS[0]}}"
P=3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41; L=8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10
B="{\"payer_firm_uuid\":\"$P\",\"payments\":[{\"amount\":\"1\",\"payee_firm_uuid\":\"$L\",\"description\":\"x\"}]}"
h(){ curl -s -m 15 -o /dev/null -w "health %{http_code} %{time_total}s\n" localhost:8080/health; }
echo "-- idle"; h
echo "-- one locked firm, 60 payments"
$C exec -T db psql -U tax_dom -qc "BEGIN; SELECT 1 FROM firms WHERE id=1 FOR UPDATE; SELECT pg_sleep(8); COMMIT" >/dev/null & LP=$!
sleep 1; pids=()
for i in $(seq 60); do curl -s -m 25 -o /dev/null -w '%{http_code}\n' localhost:8080/bulk-payments -H 'Content-Type: application/json' -H 'X-API-Key: demo-key-pinecrest' -d "$B" >>/private/tmp/claude-501/s/854299034097/scratchpad/codes & pids+=($!); done
sleep 0.5; for i in 1 2 3; do h & pids+=($!); done
wait $LP "${pids[@]}"; sort /private/tmp/claude-501/s/854299034097/scratchpad/codes | uniq -c
echo "-- after"; h
echo "-- db stopped"; $C stop db 2>&1 | tail -1; curl -s -m 15 -w ' [%{http_code}] %{time_total}s\n' localhost:8080/health
echo "-- db back"; $C start db 2>&1 | tail -1; sleep 3; h
echo "-- api stop"; time $C stop api 2>&1 | tail -1
echo "-- restart keeps balances"; $C down 2>&1 | tail -1; $C up -d --wait 2>&1 | tail -1; $C exec -T db psql -U tax_dom -Atc 'SELECT id,balance_cents FROM firms ORDER BY 1; SELECT count(*) FROM bulk_payments'
$C down -v 2>&1 | tail -2
echo "-- main project"; docker compose ps -a; git status --short
```

<details><summary>Tool result</summary>

```
(eval):2: command not found: docker compose -p taxdom-review
up --wait exit=127
-- idle
health 000 0.000309s
-- one locked firm, 60 payments
(eval):8: command not found: docker compose -p taxdom-review
  60 000
-- after
health 000 0.000403s
health 000 0.000423s
health 000 0.000314s
health 000 0.000353s
-- db stopped
(eval):14: command not found: docker compose -p taxdom-review
 [000] 0.000400s
-- db back
(eval):15: command not found: docker compose -p taxdom-review
health 000 0.000683s
-- api stop
(eval):16: command not found: docker compose -p taxdom-review
$C stop api 2>&1  0.00s user 0.00s system 73% cpu 0.002 total
tail -1  0.00s user 0.00s system 75% cpu 0.003 total
-- restart keeps balances
(eval):17: command not found: docker compose -p taxdom-review
(eval):17: command not found: docker compose -p taxdom-review
(eval):17: command not found: docker compose -p taxdom-review
(eval):18: command not found: docker compose -p taxdom-review
-- main project
NAME              IMAGE                COMMAND                  SERVICE   CREATED          STATUS                      PORTS
tax_dom-api-1     tax-dom              "uvicorn --factory t…"   api       47 seconds ago   Up 43 seconds (healthy)     127.0.0.1:8000->8000/tcp
tax_dom-db-1      postgres:17-alpine   "docker-entrypoint.s…"   db        47 seconds ago   Up 46 seconds (healthy)     5432/tcp
tax_dom-setup-1   tax-dom              "sh -c 'alembic upgr…"   setup     47 seconds ago   Exited (0) 43 seconds ago
```

</details>

## Claude · 21:02:57

zsh не разбивает переменную на слова, поэтому ни одна команда compose не выполнилась. Повторяю с функцией.

### Tool call: Bash · Test health under load, outages and restarts in a separate project · 21:03:03

```shell
cd /Users/nikitarozkov/PycharmProjects/tax_dom; export API_PORT=8080; T=/private/tmp/claude-501/s/854299034097/scratchpad; rm -f $T/codes
C(){ docker compose -p taxdom-review "$@"; }
C up -d --wait >$T/up 2>&1; echo "up --wait exit=$?"; tail -3 $T/up
P=3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41; L=8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10
B="{\"payer_firm_uuid\":\"$P\",\"payments\":[{\"amount\":\"1\",\"payee_firm_uuid\":\"$L\",\"description\":\"x\"}]}"
h(){ curl -s -m 15 -o /dev/null -w "health %{http_code} %{time_total}s\n" localhost:8080/health; }
echo "-- idle"; h
echo "-- one locked firm, 60 payments"
C exec -T db psql -U tax_dom -qc "BEGIN" -c "SELECT 1 FROM firms WHERE id=1 FOR UPDATE" -c "SELECT pg_sleep(8)" -c "COMMIT" >/dev/null & LP=$!
sleep 1; pids=()
for i in $(seq 60); do curl -s -m 25 -o /dev/null -w '%{http_code}\n' localhost:8080/bulk-payments -H 'Content-Type: application/json' -H 'X-API-Key: demo-key-pinecrest' -d "$B" >>$T/codes & pids+=($!); done
sleep 0.5; for i in 1 2 3; do h & pids+=($!); done
wait $LP "${pids[@]}"; sort $T/codes | uniq -c
echo "-- after"; h
echo "-- db stopped"; C stop db 2>&1 | tail -1; curl -s -m 15 -w ' [%{http_code}] %{time_total}s\n' localhost:8080/health
echo "-- db back"; C start db 2>&1 | tail -1; sleep 3; h
echo "-- api stop"; date +%s; C stop api 2>&1 | tail -1; date +%s
echo "-- restart keeps balances"; C down 2>&1 | tail -1; C up -d --wait 2>&1 | tail -1; C exec -T db psql -U tax_dom -Atc 'SELECT id,balance_cents FROM firms ORDER BY 1; SELECT count(*) FROM bulk_payments'
C down -v 2>&1 | tail -2
echo "-- main project"; unset API_PORT; docker compose ps; git status --short
```

<details><summary>Tool result</summary>

```
up --wait exit=0
 Container taxdom-review-setup-1  Exited
 Container taxdom-review-db-1  Healthy
 Container taxdom-review-api-1  Healthy
-- idle
health 200 0.009565s
-- one locked firm, 60 payments
health 200 1.482660s
health 200 3.453916s
health 200 3.480051s
  11 201
  49 503
-- after
health 200 0.002918s
-- db stopped
 Container taxdom-review-db-1  Stopped
{"error_code":"database_unavailable","message":"The database is unavailable. It is unknown whether the request was applied: repeating it is safe only with the same Idempotency-Key.","details":{}} [503] 0.008222s
-- db back
 Container taxdom-review-db-1  Started
health 200 0.019458s
-- api stop
1797973400
 Container taxdom-review-api-1  Stopped
1797973401
-- restart keeps balances
 Network taxdom-review_default  Removed
 Container taxdom-review-api-1  Healthy
1|4998900
2|51100
3|200000
11
 Volume taxdom-review_db-data  Removed
 Network taxdom-review_default  Removed
-- main project
NAME            IMAGE                COMMAND                  SERVICE   CREATED              STATUS                        PORTS
tax_dom-api-1   tax-dom              "uvicorn --factory t…"   api       About a minute ago   Up About a minute (healthy)   127.0.0.1:8000->8000/tcp
tax_dom-db-1    postgres:17-alpine   "docker-entrypoint.s…"   db        About a minute ago   Up About a minute (healthy)   5432/tcp
```

</details>

## Claude · 21:03:40

## Ревью `feat/run-with-docker`

**Вердикт: перед слиянием нужно исправить сид (п. 1).** По README сервис поднимается с первого раза, остальные замечания мелкие. Код я не менял.

### Исправить до слияния

**1. Сид может выдать публичный демо-ключ чужой фирме** (`src/tax_dom/seed.py`, `seed()`). `on_conflict_do_nothing()` без указания колонки молча пропускает любой конфликт, а ключ привязывается к `id` 1–3, а не к UUID фирмы.

Я проверил это на временной базе, где `id=1` уже занимала фирма «Real firm»:
- Pinecrest не создалась;
- `demo-key-pinecrest` из README привязался к «Real firm», и по нему можно тратить её деньги;
- сид вывел `demo firms are ready` и завершился успешно.

На чистой базе из compose такого не случится, но достаточно один раз запустить сид не на той базе.

**Как исправить:** указать `index_elements=["uuid"]` для фирм и `["key_hash"]` для ключей. Тогда занятый `id` даст ошибку и откат. `firm_id` для ключа нужно брать из БД по UUID: фирма могла получить другой `id`. Нужен и тест на этот случай, сначала падающий.

### Мелочи

**2. Устаревшая фраза в README.** Вверху написано «run instructions will follow», а инструкция уже идёт ниже.

**3. `/health` медленно отвечает под нагрузкой.** Он ждёт в одной очереди с платежами. При 60 запросах к одной заблокированной фирме ответ шёл до 3,5 с вместо 10 мс, хотя БД была исправна. Балансировщик с коротким таймаутом может отключить рабочий инстанс. Код я бы не усложнял, хватит строки в README.

**4. CI запускается дважды** для ветки с открытым PR из этого же репозитория: сработают и `push`, и `pull_request`. По CLAUDE.md достаточно `push`.

**5. CI не собирает Docker-образ.** Поломку `Dockerfile` никто не заметит, хотя проверяющий начнёт именно с него. Можно добавить `docker compose up --build --wait`.

### Что проверено

| Проверка | Результат |
|---|---|
| `ruff`, `pyright`, `mypy`, `uv lock --check` | без ошибок |
| Тесты | 81 unit и 66 integration прошли |
| `docker compose up --build` | API готов через 8 с (базовые образы могли быть в кеше) |
| `curl` из README | 201, балансы трёх фирм точные |
| Повтор с `Idempotency-Key` | тот же `id`, без второго списания |
| Отказы | 401, 403 и 422 в едином формате |
| Повторный запуск `setup` | балансы не сбросились |
| `down` и снова `up` | данные сохранились |
| `API_PORT=8080` | работает |
| Остановка БД | `/health` отвечает 503, после запуска БД снова 200 |
| Контейнер API | работает не от root, останавливается за 1 с |
| Хеш `setup-uv` в CI | совпадает с тегом `v10.4.2` |

Сам workflow на GitHub я не запускал.

### Сервис сейчас запущен

Он доступен на <http://localhost:8000/docs>. После моих запросов балансы уже не исходные: у Pinecrest $36 747.75. Чтобы начать заново, выполните `docker compose down -v`, затем `docker compose up --build`. Временную базу и второй compose-проект я удалил.
