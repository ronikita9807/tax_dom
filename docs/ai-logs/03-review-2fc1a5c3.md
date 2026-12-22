# Review session `2fc1a5c3-81eb-4ef7-8d35-f93a2c501cec`

Times are in UTC.

## User · 20:17:25

<command-name>/clear</command-name>
            <command-message>clear</command-message>
            <command-args></command-args>

## User · 20:20:44

Проведи ревью ветки feat/bulk-payment-endpoint относительно main по правилам из CLAUDE.md. Особое внимание блокировкам и границе транзакции.

## Claude · 20:20:46

Начну с диффа и контекста ветки.

### Tool call: Bash · Show branch diff for source code · 20:20:47

```shell
git status --short && git diff --stat main...HEAD && git diff main...HEAD -- src migrations pyproject.toml
```

### Tool call: Bash · Print all current source files · 20:20:48

```shell
git ls-files | grep -v docs/ ; for f in $(git ls-files src | grep '\.py$'); do echo "=== $f"; cat -n $f; done
```

### Tool call: Bash · Show test and docs diff, fixtures and migrations · 20:20:49

```shell
git diff main...HEAD -- tests README.md CLAUDE.md; cat tests/conftest.py; cat migrations/versions/*.py
```

### Tool call: Bash · Run linters, type checkers and tests · 20:20:50

```shell
uv run ruff check . ; uv run ruff format --check . ; uv run pyright ; uv run mypy ; uv run pytest -q 2>&1 | tail -30
```

<details><summary>Tool result</summary>

```
 CLAUDE.md                                |  17 ++--
 README.md                                |  25 ++++-
 src/tax_dom/main.py                      |   5 +
 src/tax_dom/payments/api.py              |  44 +++++++++
 src/tax_dom/payments/commands.py         |   4 +
 src/tax_dom/payments/dependencies.py     |  16 ++++
 src/tax_dom/payments/domain.py           |  30 +++++-
 src/tax_dom/payments/dto.py              |  67 ++++++++++++++
 src/tax_dom/payments/infra/repository.py |  84 +++++++++++++++++
 src/tax_dom/payments/ports.py            |  27 ++++++
 src/tax_dom/payments/service.py          |  41 +++++++++
 src/tax_dom/shared/db.py                 |   2 +
 src/tax_dom/shared/error_handlers.py     |  31 +++++++
 tests/conftest.py                        |  13 ++-
 tests/payments/conftest.py               |  26 ++++++
 tests/payments/database.py               |  13 +++
 tests/payments/fakes.py                  |  47 ++++++++++
 tests/payments/sample.py                 |  27 ++++++
 tests/payments/test_api.py               | 151 +++++++++++++++++++++++++++++++
 tests/payments/test_schema.py            |  20 ++--
 tests/payments/test_service.py           |  45 +++++++++
 21 files changed, 715 insertions(+), 20 deletions(-)
diff --git a/src/tax_dom/main.py b/src/tax_dom/main.py
index 8b9f6a9..e680c95 100644
--- a/src/tax_dom/main.py
+++ b/src/tax_dom/main.py
@@ -1,3 +1,4 @@
+import logging
 from collections.abc import AsyncGenerator
 from contextlib import asynccontextmanager
 
@@ -5,6 +6,7 @@ from anyio.to_thread import current_default_thread_limiter
 from fastapi import FastAPI
 from sqlalchemy.orm import sessionmaker
 
+from tax_dom.payments.api import router as payments_router
 from tax_dom.shared.db import build_engine
 from tax_dom.shared.error_handlers import register_error_handlers
 from tax_dom.shared.settings import Settings, get_settings
@@ -13,6 +15,8 @@ from tax_dom.shared.settings import Settings, get_settings
 def create_app(settings: Settings | None = None) -> FastAPI:
     """Build the application; run it with ``uvicorn --factory tax_dom.main:create_app``."""
     app_settings = settings or get_settings()
+    # Uvicorn configures only its own loggers; without this, INFO records of ours are dropped.
+    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
 
     @asynccontextmanager
     async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
@@ -32,4 +36,5 @@ def create_app(settings: Settings | None = None) -> FastAPI:
 
     app = FastAPI(title="Firm Payments", version="0.1.0", lifespan=lifespan)
     register_error_handlers(app)
+    app.include_router(payments_router)
     return app
diff --git a/src/tax_dom/payments/api.py b/src/tax_dom/payments/api.py
new file mode 100644
index 0000000..db00d67
--- /dev/null
+++ b/src/tax_dom/payments/api.py
@@ -0,0 +1,44 @@
+from http import HTTPStatus
+
+from fastapi import APIRouter
+
+from tax_dom.payments.commands import CreateBulkPaymentCommand
+from tax_dom.payments.dependencies import BulkPaymentsServiceDep
+from tax_dom.payments.dto import BulkPaymentDTO
+from tax_dom.shared.error_handlers import ErrorDTO
+
+router = APIRouter(tags=["payments"])
+
+
+@router.post(
+    "/bulk-payments",
+    summary="Pay many firms at once",
+    status_code=HTTPStatus.CREATED,
+    responses={
+        HTTPStatus.UNPROCESSABLE_ENTITY: {
+            "model": ErrorDTO,
+            "description": "Denied: nothing was applied.",
+        },
+        HTTPStatus.SERVICE_UNAVAILABLE: {
+            "model": ErrorDTO,
+            "description": "The database is busy or unavailable.",
+        },
+    },
+)
+def create_bulk_payment(
+    command: CreateBulkPaymentCommand, service: BulkPaymentsServiceDep
+) -> BulkPaymentDTO:
+    """Apply all payments of the request, or none of them.
+
+    On **201** the money has already moved: the payer is debited and every payee is credited.
+
+    On **422** nothing has changed; `error_code` tells why:
+    - `invalid_request`: the body is malformed;
+    - `self_payment`: the payer is also a payee;
+    - `unknown_firm`: `details.firm_uuids` lists the firms that do not exist;
+    - `insufficient_funds`: the balance is below `details.required_amount`.
+
+    On **503** with `database_busy` nothing was applied and the request can be repeated; with
+    `database_unavailable` the outcome is unknown.
+    """
+    return service.create(command)
diff --git a/src/tax_dom/payments/commands.py b/src/tax_dom/payments/commands.py
index a65a0c7..5974122 100644
--- a/src/tax_dom/payments/commands.py
+++ b/src/tax_dom/payments/commands.py
@@ -83,3 +83,7 @@ class CreateBulkPaymentCommand(BaseModel):
         Field(min_length=1, max_length=MAX_PAYMENTS),
         BeforeValidator(_within_payment_limit),
     ]
+
+    @property
+    def total_cents(self) -> int:
+        return sum(payment.amount_cents for payment in self.payments)
diff --git a/src/tax_dom/payments/dependencies.py b/src/tax_dom/payments/dependencies.py
new file mode 100644
index 0000000..d1378e1
--- /dev/null
+++ b/src/tax_dom/payments/dependencies.py
@@ -0,0 +1,16 @@
+from typing import Annotated
+
+from fastapi import Depends
+
+from tax_dom.payments.infra.repository import PostgreSQLPaymentsRepository
+from tax_dom.payments.service import BulkPaymentsService
+from tax_dom.shared.dependencies import SessionDep
+
+
+def get_bulk_payments_service(session: SessionDep) -> BulkPaymentsService:
+    return BulkPaymentsService(
+        repository=PostgreSQLPaymentsRepository(session), transactions=session
+    )
+
+
+type BulkPaymentsServiceDep = Annotated[BulkPaymentsService, Depends(get_bulk_payments_service)]
diff --git a/src/tax_dom/payments/domain.py b/src/tax_dom/payments/domain.py
index 11287d3..579c9d9 100644
--- a/src/tax_dom/payments/domain.py
+++ b/src/tax_dom/payments/domain.py
@@ -3,6 +3,7 @@
 from collections import Counter
 from collections.abc import Iterable, Mapping
 from dataclasses import dataclass
+from datetime import datetime
 from enum import StrEnum
 from uuid import UUID
 
@@ -29,10 +30,30 @@ class Settlement:
     """Money movement of an accepted request: the debit equals the sum of the credits."""
 
     payer: Firm
+    payee_ids: Mapping[UUID, int]
     total_cents: int
     credits_cents: Mapping[UUID, int]
 
 
+@dataclass(frozen=True, slots=True)
+class Payment:
+    id: int
+    payee_firm_uuid: UUID
+    amount_cents: int
+    description: str
+
+
+@dataclass(frozen=True, slots=True)
+class BulkPayment:
+    """An applied request; payments keep the order of the request."""
+
+    id: int
+    created_at: datetime
+    payer_firm_uuid: UUID
+    total_cents: int
+    payments: tuple[Payment, ...]
+
+
 def settle(command: CreateBulkPaymentCommand, firms: Iterable[Firm]) -> Settlement:
     """Accept the request as a whole or raise ``RequestDeniedError``.
 
@@ -59,7 +80,7 @@ def settle(command: CreateBulkPaymentCommand, firms: Iterable[Firm]) -> Settleme
         )
 
     payer = firms_by_uuid[payer_uuid]
-    total_cents = credits_cents.total()
+    total_cents = command.total_cents
     if payer.balance_cents < total_cents:
         # The balance itself is left out: error bodies tend to end up in third-party logs.
         raise RequestDeniedError(
@@ -67,4 +88,9 @@ def settle(command: CreateBulkPaymentCommand, firms: Iterable[Firm]) -> Settleme
             message="The balance does not cover all payments of the request.",
             details={"required_amount": format_amount(total_cents)},
         )
-    return Settlement(payer=payer, total_cents=total_cents, credits_cents=credits_cents)
+    return Settlement(
+        payer=payer,
+        payee_ids={uuid: firms_by_uuid[uuid].id for uuid in credits_cents},
+        total_cents=total_cents,
+        credits_cents=credits_cents,
+    )
diff --git a/src/tax_dom/payments/dto.py b/src/tax_dom/payments/dto.py
new file mode 100644
index 0000000..9c77764
--- /dev/null
+++ b/src/tax_dom/payments/dto.py
@@ -0,0 +1,67 @@
+from datetime import datetime
+from typing import Annotated, Self
+from uuid import UUID
+
+from pydantic import BaseModel, ConfigDict, Field
+
+from tax_dom.payments.domain import BulkPayment
+from tax_dom.payments.money import format_amount
+
+DollarAmount = Annotated[str, Field(description="US dollars with 2 decimal places.")]
+
+
+class PaymentDTO(BaseModel):
+    model_config = ConfigDict(frozen=True)
+
+    id: int
+    payee_firm_uuid: UUID
+    amount: DollarAmount
+    description: str
+
+
+class BulkPaymentDTO(BaseModel):
+    """An applied bulk payment; payments are in the order of the request."""
+
+    model_config = ConfigDict(
+        frozen=True,
+        json_schema_extra={
+            "example": {
+                "id": 1,
+                "created_at": "2026-08-31T12:00:00Z",
+                "payer_firm_uuid": "3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41",
+                "total_amount": "1200.75",
+                "payments": [
+                    {
+                        "id": 1,
+                        "payee_firm_uuid": "8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10",
+                        "amount": "1200.75",
+                        "description": "Bookkeeping cleanup, 3 clients",
+                    }
+                ],
+            }
+        },
+    )
+
+    id: int
+    created_at: datetime
+    payer_firm_uuid: UUID
+    total_amount: DollarAmount
+    payments: tuple[PaymentDTO, ...]
+
+    @classmethod
+    def from_domain(cls, bulk_payment: BulkPayment) -> Self:
+        return cls(
+            id=bulk_payment.id,
+            created_at=bulk_payment.created_at,
+            payer_firm_uuid=bulk_payment.payer_firm_uuid,
+            total_amount=format_amount(bulk_payment.total_cents),
+            payments=tuple(
+                PaymentDTO(
+                    id=payment.id,
+                    payee_firm_uuid=payment.payee_firm_uuid,
+                    amount=format_amount(payment.amount_cents),
+                    description=payment.description,
+                )
+                for payment in bulk_payment.payments
+            ),
+        )
diff --git a/src/tax_dom/payments/infra/repository.py b/src/tax_dom/payments/infra/repository.py
new file mode 100644
index 0000000..c79ba98
--- /dev/null
+++ b/src/tax_dom/payments/infra/repository.py
@@ -0,0 +1,84 @@
+from collections.abc import Collection
+from uuid import UUID
+
+from sqlalchemy import BigInteger, Integer, column, insert, select, update, values
+from sqlalchemy.orm import Session
+
+from tax_dom.payments.commands import CreateBulkPaymentCommand
+from tax_dom.payments.domain import BulkPayment, Firm, Payment, Settlement
+from tax_dom.payments.infra.orm import BulkPaymentRow, FirmRow, PaymentRow
+
+
+class PostgreSQLPaymentsRepository:
+    def __init__(self, session: Session) -> None:
+        self._session = session
+
+    def lock_firms(self, uuids: Collection[UUID]) -> list[Firm]:
+        # ORDER BY is what prevents deadlocks: PostgreSQL locks the rows in the sorted order.
+        rows = self._session.execute(
+            select(FirmRow.id, FirmRow.uuid, FirmRow.balance_cents)
+            .where(FirmRow.uuid.in_([str(uuid) for uuid in uuids]))
+            .order_by(FirmRow.id)
+            .with_for_update()
+        )
+        return [
+            Firm(id=row.id, uuid=UUID(row.uuid), balance_cents=row.balance_cents) for row in rows
+        ]
+
+    def apply(self, command: CreateBulkPaymentCommand, settlement: Settlement) -> BulkPayment:
+        self._change_balances(settlement)
+        bulk_payment = self._session.execute(
+            insert(BulkPaymentRow)
+            .values(payer_firm_id=settlement.payer.id, total_cents=settlement.total_cents)
+            .returning(BulkPaymentRow.id, BulkPaymentRow.created_at)
+        ).one()
+        payment_ids = self._insert_payments(command, settlement, bulk_payment.id)
+        return BulkPayment(
+            id=bulk_payment.id,
+            created_at=bulk_payment.created_at,
+            payer_firm_uuid=command.payer_firm_uuid,
+            total_cents=settlement.total_cents,
+            payments=tuple(
+                Payment(
+                    id=payment_ids[position],
+                    payee_firm_uuid=payment.payee_firm_uuid,
+                    amount_cents=payment.amount_cents,
+                    description=payment.description,
+                )
+                for position, payment in enumerate(command.payments)
+            ),
+        )
+
+    def _change_balances(self, settlement: Settlement) -> None:
+        changes = [(settlement.payer.id, -settlement.total_cents)] + [
+            (settlement.payee_ids[uuid], cents) for uuid, cents in settlement.credits_cents.items()
+        ]
+        change = values(
+            column("firm_id", Integer), column("cents", BigInteger), name="change"
+        ).data(changes)
+        self._session.execute(
+            update(FirmRow)
+            .where(FirmRow.id == change.c.firm_id)
+            .values(balance_cents=FirmRow.balance_cents + change.c.cents)
+            .execution_options(synchronize_session=False)
+        )
+
+    def _insert_payments(
+        self, command: CreateBulkPaymentCommand, settlement: Settlement, bulk_payment_id: int
+    ) -> dict[int, int]:
+        """Insert all payments at once and return their ids by position in the request."""
+        rows = self._session.execute(
+            insert(PaymentRow).returning(PaymentRow.position, PaymentRow.id),
+            [
+                {
+                    "bulk_payment_id": bulk_payment_id,
+                    "position": position,
+                    "payer_firm_id": settlement.payer.id,
+                    "payee_firm_id": settlement.payee_ids[payment.payee_firm_uuid],
+                    "amount_cents": payment.amount_cents,
+                    "description": payment.description,
+                }
+                for position, payment in enumerate(command.payments)
+            ],
+        )
+        return {row.position: row.id for row in rows}
diff --git a/src/tax_dom/payments/ports.py b/src/tax_dom/payments/ports.py
new file mode 100644
index 0000000..1420ab0
--- /dev/null
+++ b/src/tax_dom/payments/ports.py
@@ -0,0 +1,27 @@
+from collections.abc import Collection
+from contextlib import AbstractContextManager
+from typing import Protocol
+from uuid import UUID
+
+from tax_dom.payments.commands import CreateBulkPaymentCommand
+from tax_dom.payments.domain import BulkPayment, Firm, Settlement
+
+
+class PaymentsRepository(Protocol):
+    def lock_firms(self, uuids: Collection[UUID]) -> list[Firm]:
+        """Return the existing firms, locked until the end of the transaction.
+
+        Locks are always taken in the order of firm ids: requests that share firms then wait
+        for each other instead of deadlocking.
+        """
+        ...
+
+    def apply(self, command: CreateBulkPaymentCommand, settlement: Settlement) -> BulkPayment:
+        """Move the money and store the payments; the firms must be locked."""
+        ...
+
+
+class TransactionManager(Protocol):
+    def begin(self) -> AbstractContextManager[object]:
+        """Commit when the block succeeds, roll back when it raises."""
+        ...
diff --git a/src/tax_dom/payments/service.py b/src/tax_dom/payments/service.py
new file mode 100644
index 0000000..96e74dc
--- /dev/null
+++ b/src/tax_dom/payments/service.py
@@ -0,0 +1,41 @@
+import logging
+
+from tax_dom.payments.commands import CreateBulkPaymentCommand
+from tax_dom.payments.domain import settle
+from tax_dom.payments.dto import BulkPaymentDTO
+from tax_dom.payments.money import format_amount
+from tax_dom.payments.ports import PaymentsRepository, TransactionManager
+from tax_dom.shared.exceptions import RequestDeniedError
+
+logger = logging.getLogger(__name__)
+
+
+class BulkPaymentsService:
+    def __init__(self, repository: PaymentsRepository, transactions: TransactionManager) -> None:
+        self._repository = repository
+        self._transactions = transactions
+
+    def create(self, command: CreateBulkPaymentCommand) -> BulkPaymentDTO:
+        """Apply all payments in one transaction or raise ``RequestDeniedError``."""
+        firm_uuids = {command.payer_firm_uuid, *(p.payee_firm_uuid for p in command.payments)}
+        try:
+            with self._transactions.begin():
+                firms = self._repository.lock_firms(firm_uuids)
+                settlement = settle(command, firms)
+                bulk_payment = self._repository.apply(command, settlement)
+        except RequestDeniedError as error:
+            self._log_outcome(command, f"denied error_code={error.error_code}")
+            raise
+        # Logged after the block: only now is the transaction committed.
+        self._log_outcome(command, f"applied id={bulk_payment.id}")
+        return BulkPaymentDTO.from_domain(bulk_payment)
+
+    @staticmethod
+    def _log_outcome(command: CreateBulkPaymentCommand, outcome: str) -> None:
+        logger.info(
+            "bulk payment %s payer=%s payments=%d total=%s",
+            outcome,
+            command.payer_firm_uuid,
+            len(command.payments),
+            format_amount(command.total_cents),
+        )
diff --git a/src/tax_dom/shared/db.py b/src/tax_dom/shared/db.py
index aa21710..630084e 100644
--- a/src/tax_dom/shared/db.py
+++ b/src/tax_dom/shared/db.py
@@ -27,6 +27,8 @@ def build_engine(settings: Settings) -> Engine:
     }
     return create_engine(
         str(settings.database_url),
+        # Statement parameters contain payment descriptions: keep them out of error messages.
+        hide_parameters=True,
         pool_pre_ping=True,
         pool_size=settings.db_pool_size,
         max_overflow=settings.db_max_overflow,
diff --git a/src/tax_dom/shared/error_handlers.py b/src/tax_dom/shared/error_handlers.py
index 179a8e0..fc86fa2 100644
--- a/src/tax_dom/shared/error_handlers.py
+++ b/src/tax_dom/shared/error_handlers.py
@@ -1,3 +1,4 @@
+import logging
 from collections.abc import Mapping
 from http import HTTPStatus
 
@@ -5,11 +6,23 @@ from fastapi import FastAPI, Request
 from fastapi.encoders import jsonable_encoder
 from fastapi.exceptions import RequestValidationError
 from fastapi.responses import JSONResponse
+from psycopg import errors as pg_errors
 from pydantic import BaseModel, ConfigDict
+from sqlalchemy.exc import OperationalError
+from sqlalchemy.exc import TimeoutError as PoolTimeoutError
 from starlette.exceptions import HTTPException
 
 from tax_dom.shared.exceptions import RequestDeniedError
 
+logger = logging.getLogger(__name__)
+
+# PostgreSQL rolled the transaction back, so repeating the request is safe.
+_ROLLED_BACK_BY_DATABASE = (
+    pg_errors.LockNotAvailable,
+    pg_errors.QueryCanceled,
+    pg_errors.DeadlockDetected,
+)
+
 
 class ErrorDTO(BaseModel):
     """The only error body the API returns, whatever the status code."""
@@ -25,6 +38,8 @@ def register_error_handlers(app: FastAPI) -> None:
     app.exception_handler(RequestDeniedError)(_handle_request_denied)
     app.exception_handler(RequestValidationError)(_handle_invalid_request)
     app.exception_handler(HTTPException)(_handle_http_exception)
+    app.exception_handler(PoolTimeoutError)(_handle_database_failure)
+    app.exception_handler(OperationalError)(_handle_database_failure)
     app.exception_handler(Exception)(_handle_unexpected_error)
 
 
@@ -82,6 +97,22 @@ def _handle_http_exception(_: Request, exc: HTTPException) -> JSONResponse:
     )
 
 
+def _handle_database_failure(_: Request, exc: OperationalError | PoolTimeoutError) -> JSONResponse:
+    logger.warning("database failure: %s", exc)
+    if isinstance(exc, PoolTimeoutError) or isinstance(exc.orig, _ROLLED_BACK_BY_DATABASE):
+        return _error_response(
+            HTTPStatus.SERVICE_UNAVAILABLE,
+            error_code="database_busy",
+            message="The service is busy. Nothing was applied, the request can be repeated.",
+        )
+    # The connection may have been lost during COMMIT, so we must not claim either outcome.
+    return _error_response(
+        HTTPStatus.SERVICE_UNAVAILABLE,
+        error_code="database_unavailable",
+        message="The database is unavailable. It is unknown whether the request was applied.",
+    )
+
+
 def _handle_unexpected_error(_: Request, __: Exception) -> JSONResponse:
     # Starlette re-raises the exception after responding, so the server logs the traceback.
     return _error_response(
```

</details>

<details><summary>Tool result</summary>

```
<persisted-output>
Output too large (39KB). Full output saved to: /Users/nikitarozkov/.claude/projects/-Users-nikitarozkov-PycharmProjects-tax-dom/2fc1a5c3-81eb-4ef7-8d35-f93a2c501cec/tool-results/bl6kzca72.txt

Preview (first 2KB):
.gitignore
.python-version
CLAUDE.md
README.md
migrations/env.py
migrations/script.py.mako
migrations/versions/0001_create_payment_tables.py
pyproject.toml
src/tax_dom/__init__.py
src/tax_dom/auth/__init__.py
src/tax_dom/auth/orm.py
src/tax_dom/main.py
src/tax_dom/payments/__init__.py
src/tax_dom/payments/api.py
src/tax_dom/payments/commands.py
src/tax_dom/payments/dependencies.py
src/tax_dom/payments/domain.py
src/tax_dom/payments/dto.py
src/tax_dom/payments/infra/__init__.py
src/tax_dom/payments/infra/orm.py
src/tax_dom/payments/infra/repository.py
src/tax_dom/payments/money.py
src/tax_dom/payments/ports.py
src/tax_dom/payments/service.py
src/tax_dom/shared/__init__.py
src/tax_dom/shared/db.py
src/tax_dom/shared/dependencies.py
src/tax_dom/shared/error_handlers.py
src/tax_dom/shared/exceptions.py
src/tax_dom/shared/settings.py
tests/__init__.py
tests/conftest.py
tests/payments/__init__.py
tests/payments/conftest.py
tests/payments/database.py
tests/payments/fakes.py
tests/payments/sample.py
tests/payments/test_api.py
tests/payments/test_commands.py
tests/payments/test_domain.py
tests/payments/test_money.py
tests/payments/test_schema.py
tests/payments/test_service.py
tests/shared/__init__.py
tests/shared/test_db.py
tests/shared/test_error_handlers.py
tests/shared/test_settings.py
tests/test_migrations.py
uv.lock
=== src/tax_dom/__init__.py
=== src/tax_dom/auth/__init__.py
=== src/tax_dom/auth/orm.py
     1	from sqlalchemy import CheckConstraint, ForeignKey, Identity, Text
     2	from sqlalchemy.orm import Mapped, mapped_column
     3	
     4	from tax_dom.shared.db import Base
     5	
     6	
     7	class ApiKeyRow(Base):
     8	    """An API key of a firm; a firm may have several, which allows rotation."""
     9	
    10	    __tablename__ = "api_keys"
    11	    __table_args__ = (
    12	        # Rejects a plain key stored by mistake.
    13	        CheckConstraint("key_hash ~ '^[0-9a-f]{64}$'", name="key_hash_is_sha256"),
    14	    )
    15	
...
</persisted-output>
```

</details>

<details><summary>Tool result</summary>

```
diff --git a/CLAUDE.md b/CLAUDE.md
index fd7eb0d..49ea943 100644
--- a/CLAUDE.md
+++ b/CLAUDE.md
@@ -49,8 +49,12 @@ Python 3.14, `uv`, src-layout (`src/tax_dom/`). Модульная гексаг
   возвращаем требуемую сумму, но не текущий баланс.
 - **401** — нет API-ключа или он неизвестен; **403** — ключ принадлежит не фирме из
   `payer_firm_uuid`.
-- **503** — не дождались блокировки или сработал таймаут БД; запрос не применён, его можно
-  повторить. Повторяет клиент, сервис сам транзакцию не перезапускает.
+- **503** — два разных случая, различаем по `error_code`:
+  - `database_busy`: таймаут блокировки, запроса или пула, дедлок. Ничего не применено,
+    запрос можно повторить;
+  - `database_unavailable`: нет связи с БД. Связь могла оборваться во время commit, поэтому
+    **исход неизвестен**, и обещать «ничего не применено» нельзя.
+  Повторяет клиент, сервис сам транзакцию не перезапускает.
 - `GET /health` — без ключа, делает `SELECT 1`; БД недоступна → 503.
 
 ### Доступ по API-ключу
@@ -154,7 +158,8 @@ Python 3.14, `uv`, src-layout (`src/tax_dom/`). Модульная гексаг
 
 ### Логирование
 Одна строка на запрос: исход, `error_code`, UUID плательщика, число платежей, общая сумма.
-Описания платежей и ключи не логируем.
+Описания платежей и ключи не логируем; `hide_parameters=True` убирает их и из ошибок
+SQLAlchemy. Успех логируется после commit.
 
 ---
 
@@ -166,8 +171,8 @@ Python 3.14, `uv`, src-layout (`src/tax_dom/`). Модульная гексаг
 | 1 | Настройка проекта | `main` | готово |
 | 2 | Каркас приложения: настройки, пул, единый формат ошибок | `feat/app-skeleton` | готово |
 | 3 | Схема БД и миграция | `feat/database-schema` | готово |
-| 4 | Разбор запроса и правила `settle()` | `feat/payment-domain-rules` | на ревью |
-| 5 | `POST /bulk-payments`: блокировки, транзакция, 201/422/503, лог исхода | — | |
+| 4 | Разбор запроса и правила `settle()` | `feat/payment-domain-rules` | готово |
+| 5 | `POST /bulk-payments`: блокировки, транзакция, 201/422/503, лог исхода | `feat/bulk-payment-endpoint` | на ревью |
 | 6 | Тесты конкуренции | — | |
 | 7 | API-ключ | — | |
 | 8 | Идемпотентность | — | |
@@ -351,7 +356,7 @@ tests/                      # mirrors src/tax_dom
 ### Соглашения об именах
 | Что | Имя | Где |
 |---|---|---|
-| Доменная модель | `Firm`, `Settlement` | `domain.py` |
+| Доменная модель | `Firm`, `Settlement`, `BulkPayment` | `domain.py` |
 | Вход команды | `CreateBulkPaymentCommand` | `commands.py` |
 | Ответ | `BulkPaymentDTO` | `dto.py` |
 | Порт | `PaymentsRepository(Protocol)` | `ports.py` |
diff --git a/README.md b/README.md
index 3abd84d..7bdfef3 100644
--- a/README.md
+++ b/README.md
@@ -9,11 +9,31 @@ payment is applied, or none is.
 > - [x] Application skeleton: settings, connection pool, uniform error responses
 > - [x] Database schema and migration
 > - [x] Request validation and the rules that accept or deny a request
-> - [ ] `POST /bulk-payments`: row locks, transaction, concurrency tests
+> - [x] `POST /bulk-payments`: row locks and a single transaction
+> - [ ] Concurrency tests
 > - [ ] API keys
 > - [ ] Idempotency key
 > - [ ] Docker Compose, demo data, health check, CI
 
+## Approach
+
+`POST /bulk-payments` does everything in one short database transaction:
+
+1. Validate the body and convert the amounts to integer cents. No transaction is open yet.
+2. Lock the payer and all payees with one `SELECT ... ORDER BY id FOR UPDATE`.
+3. Apply the rules to the locked rows: no payment to itself, all firms exist, the balance covers
+   the total. If any rule fails, roll back and answer 422.
+4. Change the balances, store the payments, commit, and only then answer 201.
+
+The locks live in the database, so this holds for any number of server instances. Two requests
+cannot spend the same money, because the second one waits and then reads the new balance. They do
+not deadlock either, because every request locks firms in the same order. The price is that
+simultaneous payments to one popular firm wait for each other.
+
+The code is split into thin layers: the rules (`domain.py`) are pure functions, the service owns
+the transaction, and SQL is isolated in `infra/`. That is a lot of structure for one endpoint, but
+the rules can be tested without a database and the locking code can be reviewed in one place.
+
 ## Assumptions
 
 - All balances live in our own database, so one database transaction is enough: there are no
@@ -56,6 +76,9 @@ payment is applied, or none is.
   length is now checked first.
 - **Two statuses for a malformed body.** The framework answers 400 to some unparsable bodies and
   422 to others. We always answer 422.
+- **"Nothing was applied" is not always true.** If the connection drops during `COMMIT`, nobody
+  knows whether it succeeded. A 503 therefore says either `database_busy` (rolled back, safe to
+  repeat) or `database_unavailable` (outcome unknown).
 
 ## Possible improvements
 
diff --git a/tests/conftest.py b/tests/conftest.py
index 539fd5f..924cf40 100644
--- a/tests/conftest.py
+++ b/tests/conftest.py
@@ -4,7 +4,7 @@ from pathlib import Path
 import pytest
 from alembic import command
 from alembic.config import Config
-from sqlalchemy import Connection, NullPool, create_engine
+from sqlalchemy import Connection, Engine, NullPool, create_engine, text
 from testcontainers.community.postgres import PostgresContainer
 from testcontainers.core.config import testcontainers_config
 
@@ -47,3 +47,14 @@ def connection(database_url: str) -> Iterator[Connection]:
     """A connection whose changes are rolled back after the test."""
     with create_engine(database_url, poolclass=NullPool).connect() as connection:
         yield connection
+
+
+@pytest.fixture
+def engine(database_url: str) -> Iterator[Engine]:
+    """An engine for tests that commit; all tables are emptied afterwards."""
+    engine = create_engine(database_url, poolclass=NullPool)
+    yield engine
+    with engine.begin() as connection:
+        connection.execute(
+            text("TRUNCATE firms, bulk_payments, payments, api_keys RESTART IDENTITY")
+        )
diff --git a/tests/payments/conftest.py b/tests/payments/conftest.py
new file mode 100644
index 0000000..ba8e74e
--- /dev/null
+++ b/tests/payments/conftest.py
@@ -0,0 +1,26 @@
+from collections.abc import Iterator
+
+import pytest
+from fastapi.testclient import TestClient
+from sqlalchemy import Engine, text
+
+from tax_dom.main import create_app
+from tax_dom.shared.settings import Settings
+from tests.payments.sample import BALANCES
+
+
+@pytest.fixture
+def db(engine: Engine) -> Engine:
+    """The database with the three firms of the brief."""
+    with engine.begin() as connection:
+        connection.execute(
+            text("INSERT INTO firms (name, balance_cents, uuid) VALUES (:uuid, :balance, :uuid)"),
+            [{"uuid": uuid, "balance": balance} for uuid, balance in BALANCES.items()],
+        )
+    return engine
+
+
+@pytest.fixture
+def client(settings: Settings, db: Engine) -> Iterator[TestClient]:
+    with TestClient(create_app(settings)) as client:
+        yield client
diff --git a/tests/payments/database.py b/tests/payments/database.py
new file mode 100644
index 0000000..52fd320
--- /dev/null
+++ b/tests/payments/database.py
@@ -0,0 +1,13 @@
+from sqlalchemy import Engine, text
+
+
+def read_balances(engine: Engine) -> dict[str, int]:
+    with engine.connect() as connection:
+        rows = connection.execute(text("SELECT uuid, balance_cents FROM firms"))
+        return {row.uuid: row.balance_cents for row in rows}
+
+
+def count_rows(engine: Engine, table: str) -> int:
+    with engine.connect() as connection:
+        count: int = connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()
+        return count
diff --git a/tests/payments/fakes.py b/tests/payments/fakes.py
new file mode 100644
index 0000000..f18edd0
--- /dev/null
+++ b/tests/payments/fakes.py
@@ -0,0 +1,47 @@
+from collections.abc import Collection, Generator
+from contextlib import contextmanager
+from datetime import UTC, datetime
+from uuid import UUID
+
+from tax_dom.payments.commands import CreateBulkPaymentCommand
+from tax_dom.payments.domain import BulkPayment, Firm, Payment, Settlement
+
+
+class FakeTransactionManager:
+    def __init__(self) -> None:
+        self.outcome: str | None = None
+
+    @contextmanager
+    def begin(self) -> Generator[None]:
+        self.outcome = "active"
+        try:
+            yield
+        except BaseException:
+            self.outcome = "rolled back"
+            raise
+        self.outcome = "committed"
+
+
+class FakePaymentsRepository:
+    def __init__(self, firms: Collection[Firm], transactions: FakeTransactionManager) -> None:
+        self._firms = firms
+        self._transactions = transactions
+        self.applied: list[Settlement] = []
+
+    def lock_firms(self, uuids: Collection[UUID]) -> list[Firm]:
+        assert self._transactions.outcome == "active", "locks need an open transaction"
+        return [firm for firm in self._firms if firm.uuid in uuids]
+
+    def apply(self, command: CreateBulkPaymentCommand, settlement: Settlement) -> BulkPayment:
+        assert self._transactions.outcome == "active", "writes need an open transaction"
+        self.applied.append(settlement)
+        return BulkPayment(
+            id=len(self.applied),
+            created_at=datetime(2026, 8, 31, tzinfo=UTC),
+            payer_firm_uuid=command.payer_firm_uuid,
+            total_cents=settlement.total_cents,
+            payments=tuple(
+                Payment(position, p.payee_firm_uuid, p.amount_cents, p.description)
+                for position, p in enumerate(command.payments, start=1)
+            ),
+        )
diff --git a/tests/payments/sample.py b/tests/payments/sample.py
new file mode 100644
index 0000000..1724ddd
--- /dev/null
+++ b/tests/payments/sample.py
@@ -0,0 +1,27 @@
+"""The sample of the brief."""
+
+from typing import Any
+
+PINECREST = "3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41"
+LOPEZ = "8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10"
+NAIR = "e5f18b3c-2a9d-4c07-8e6b-1d4a7f9c3b25"
+UNKNOWN = "00000000-0000-4000-8000-000000000000"
+
+BALANCES = {PINECREST: 5_000_000, LOPEZ: 50_000, NAIR: 200_000}
+
+
+# Any: raw JSON bodies.
+def payment(payee: str, amount: str, description: str = "") -> dict[str, Any]:
+    return {"amount": amount, "payee_firm_uuid": payee, "description": description}
+
+
+def bulk_payment(payer: str, *payments: dict[str, Any]) -> dict[str, Any]:
+    return {"payer_firm_uuid": payer, "payments": list(payments)}
+
+
+SAMPLE_REQUEST = bulk_payment(
+    PINECREST,
+    payment(NAIR, "6250", "Overflow returns, August 2026"),
+    payment(NAIR, "5800.5", "Amended returns, August 2026"),
+    payment(LOPEZ, "1200.75", "Bookkeeping cleanup, 3 clients"),
+)
diff --git a/tests/payments/test_api.py b/tests/payments/test_api.py
new file mode 100644
index 0000000..103411e
--- /dev/null
+++ b/tests/payments/test_api.py
@@ -0,0 +1,151 @@
+from concurrent.futures import ThreadPoolExecutor
+from typing import Any
+
+import pytest
+from fastapi.testclient import TestClient
+from sqlalchemy import Engine, text
+
+from tax_dom.main import create_app
+from tax_dom.shared.settings import Settings
+from tests.payments.database import count_rows, read_balances
+from tests.payments.sample import (
+    BALANCES,
+    LOPEZ,
+    NAIR,
+    PINECREST,
+    SAMPLE_REQUEST,
+    UNKNOWN,
+    bulk_payment,
+    payment,
+)
+
+
+def test_sample_request_moves_money_and_stores_payments(client: TestClient, db: Engine) -> None:
+    response = client.post("/bulk-payments", json=SAMPLE_REQUEST)
+
+    assert response.status_code == 201
+    assert read_balances(db) == {PINECREST: 3_674_875, LOPEZ: 170_075, NAIR: 1_405_050}
+    with db.connect() as connection:
+        stored = connection.execute(
+            text(
+                "SELECT payer.uuid AS payer, payee.uuid AS payee, amount_cents, description "
+                "FROM payments "
+                "JOIN firms payer ON payer.id = payer_firm_id "
+                "JOIN firms payee ON payee.id = payee_firm_id ORDER BY position"
+            )
+        ).all()
+    assert [tuple(row) for row in stored] == [
+        (PINECREST, NAIR, 625_000, "Overflow returns, August 2026"),
+        (PINECREST, NAIR, 580_050, "Amended returns, August 2026"),
+        (PINECREST, LOPEZ, 120_075, "Bookkeeping cleanup, 3 clients"),
+    ]
+
+
+def test_response_describes_created_payments_in_request_order(
+    client: TestClient, db: Engine
+) -> None:
+    body = client.post("/bulk-payments", json=SAMPLE_REQUEST).json()
+
+    with db.connect() as connection:
+        ids = connection.execute(text("SELECT id FROM payments ORDER BY position")).scalars().all()
+        bulk_payment_id = connection.execute(text("SELECT id FROM bulk_payments")).scalar_one()
+    assert body.pop("created_at")
+    assert body == {
+        "id": bulk_payment_id,
+        "payer_firm_uuid": PINECREST,
+        "total_amount": "13251.25",
+        "payments": [
+            {"id": ids[0], **SAMPLE_REQUEST["payments"][0], "amount": "6250.00"},
+            {"id": ids[1], **SAMPLE_REQUEST["payments"][1], "amount": "5800.50"},
+            {"id": ids[2], **SAMPLE_REQUEST["payments"][2], "amount": "1200.75"},
+        ],
+    }
+
+
+def test_largest_request_is_applied(client: TestClient, db: Engine) -> None:
+    request = bulk_payment(PINECREST, *[payment(NAIR, "0.01", str(i)) for i in range(1000)])
+
+    response = client.post("/bulk-payments", json=request)
+
+    assert response.status_code == 201
+    assert [p["description"] for p in response.json()["payments"]] == [str(i) for i in range(1000)]
+    assert read_balances(db)[NAIR] == BALANCES[NAIR] + 1000
+
+
+@pytest.mark.parametrize(
+    ("request_body", "error_code"),
+    [
+        pytest.param(
+            bulk_payment(LOPEZ, payment(NAIR, "500"), payment(PINECREST, "0.01")),
+            "insufficient_funds",
+            id="one-cent-short",
+        ),
+        pytest.param(
+            bulk_payment(PINECREST, payment(NAIR, "1"), payment(UNKNOWN, "1")),
+            "unknown_firm",
+            id="unknown-payee",
+        ),
+        pytest.param(
+            bulk_payment(PINECREST, payment(NAIR, "1"), payment(PINECREST, "1")),
+            "self_payment",
+            id="self-payment",
+        ),
+        pytest.param(
+            bulk_payment(PINECREST, payment(NAIR, "1"), payment(LOPEZ, "-1")),
+            "invalid_request",
+            id="malformed",
+        ),
+    ],
+)
+def test_denied_request_changes_nothing(
+    client: TestClient, db: Engine, request_body: dict[str, Any], error_code: str
+) -> None:
+    response = client.post("/bulk-payments", json=request_body)
+
+    assert response.status_code == 422
+    assert response.json()["error_code"] == error_code
+    assert read_balances(db) == BALANCES
+    assert count_rows(db, "payments") == 0
+    assert count_rows(db, "bulk_payments") == 0
+
+
+def test_locked_firm_returns_503_and_changes_nothing(database_url: str, db: Engine) -> None:
+    settings = Settings.model_validate({"database_url": database_url, "db_lock_timeout_ms": 100})
+
+    with TestClient(create_app(settings)) as client, db.begin() as other_transaction:
+        other_transaction.execute(
+            text("SELECT id FROM firms WHERE uuid = :uuid FOR UPDATE"), {"uuid": LOPEZ}
+        )
+        response = client.post("/bulk-payments", json=SAMPLE_REQUEST)
+
+    assert response.status_code == 503
+    assert response.json()["error_code"] == "database_busy"
+    assert read_balances(db) == BALANCES
+
+
+def test_unreachable_database_returns_503_with_unknown_outcome() -> None:
+    settings = Settings.model_validate(
+        {"database_url": "postgresql+psycopg://user:s3cret@127.0.0.1:1/app"}
+    )
+
+    with TestClient(create_app(settings)) as client:
+        response = client.post("/bulk-payments", json=SAMPLE_REQUEST)
+
+    assert response.status_code == 503
+    assert response.json()["error_code"] == "database_unavailable"
+
+
+def test_more_requests_than_connections_do_not_stall_the_pool(
+    database_url: str, db: Engine
+) -> None:
+    settings = Settings.model_validate(
+        {"database_url": database_url, "db_pool_size": 2, "db_pool_timeout_seconds": 2}
+    )
+    request = bulk_payment(PINECREST, payment(NAIR, "1"))
+
+    with TestClient(create_app(settings)) as client, ThreadPoolExecutor(20) as executor:
+        futures = [executor.submit(client.post, "/bulk-payments", json=request) for _ in range(60)]
+        responses = [future.result() for future in futures]
+
+    assert {response.status_code for response in responses} == {201}
+    assert read_balances(db)[PINECREST] == BALANCES[PINECREST] - 60 * 100
diff --git a/tests/payments/test_schema.py b/tests/payments/test_schema.py
index 87803ec..9237024 100644
--- a/tests/payments/test_schema.py
+++ b/tests/payments/test_schema.py
@@ -11,7 +11,7 @@ BULK_PAYMENT_ID = 1_000_000
 
 
 @pytest.fixture
-def db(connection: Connection) -> Connection:
+def rows(connection: Connection) -> Connection:
     """Two firms (1 pays, 2 receives) and one applied bulk payment with an idempotency key."""
     connection.execute(
         text(
@@ -93,14 +93,14 @@ def db(connection: Connection) -> Connection:
     ],
 )
 def test_broken_invariant_is_rejected_by_database(
-    db: Connection, statement: str, constraint: str
+    rows: Connection, statement: str, constraint: str
 ) -> None:
     with pytest.raises(IntegrityError, match=constraint):
-        db.execute(text(statement))
+        rows.execute(text(statement))
 
 
-def test_same_idempotency_key_of_another_firm_is_accepted(db: Connection) -> None:
-    db.execute(
+def test_same_idempotency_key_of_another_firm_is_accepted(rows: Connection) -> None:
+    rows.execute(
         text(
             "INSERT INTO bulk_payments (payer_firm_id, total_cents, idempotency_key, request_hash) "
             "VALUES (2, 100, 'key', repeat('a', 64))"
@@ -108,14 +108,14 @@ def test_same_idempotency_key_of_another_firm_is_accepted(db: Connection) -> Non
     )
 
 
-def test_repeated_requests_without_idempotency_key_are_accepted(db: Connection) -> None:
-    db.execute(
+def test_repeated_requests_without_idempotency_key_are_accepted(rows: Connection) -> None:
+    rows.execute(
         text("INSERT INTO bulk_payments (payer_firm_id, total_cents) VALUES (1, 100), (1, 100)")
     )
 
 
-def test_balance_above_32_bits_is_stored(db: Connection) -> None:
-    db.execute(text("UPDATE firms SET balance_cents = 5000000000 WHERE id = 1"))
+def test_balance_above_32_bits_is_stored(rows: Connection) -> None:
+    rows.execute(text("UPDATE firms SET balance_cents = 5000000000 WHERE id = 1"))
 
-    balance = db.execute(text("SELECT balance_cents FROM firms WHERE id = 1")).scalar_one()
+    balance = rows.execute(text("SELECT balance_cents FROM firms WHERE id = 1")).scalar_one()
     assert balance == 5_000_000_000
diff --git a/tests/payments/test_service.py b/tests/payments/test_service.py
new file mode 100644
index 0000000..41a277c
--- /dev/null
+++ b/tests/payments/test_service.py
@@ -0,0 +1,45 @@
+import logging
+from uuid import UUID
+
+import pytest
+
+from tax_dom.payments.commands import CreateBulkPaymentCommand
+from tax_dom.payments.domain import Firm
+from tax_dom.payments.service import BulkPaymentsService
+from tax_dom.shared.exceptions import RequestDeniedError
+from tests.payments.fakes import FakePaymentsRepository, FakeTransactionManager
+from tests.payments.sample import LOPEZ, NAIR, bulk_payment, payment
+
+FIRMS = (Firm(1, UUID(LOPEZ), 50_000), Firm(2, UUID(NAIR), 0))
+
+
+def test_accepted_request_is_committed_and_logged_without_descriptions(
+    caplog: pytest.LogCaptureFixture,
+) -> None:
+    transactions = FakeTransactionManager()
+    repository = FakePaymentsRepository(FIRMS, transactions)
+    command = CreateBulkPaymentCommand.model_validate(
+        bulk_payment(LOPEZ, payment(NAIR, "500", "client John Doe"))
+    )
+
+    with caplog.at_level(logging.INFO):
+        result = BulkPaymentsService(repository, transactions).create(command)
+
+    assert result.total_amount == "500.00"
+    assert transactions.outcome == "committed"
+    assert caplog.messages == [f"bulk payment applied id=1 payer={LOPEZ} payments=1 total=500.00"]
+
+
+def test_denied_request_is_rolled_back_and_logged(caplog: pytest.LogCaptureFixture) -> None:
+    transactions = FakeTransactionManager()
+    repository = FakePaymentsRepository(FIRMS, transactions)
+    command = CreateBulkPaymentCommand.model_validate(bulk_payment(LOPEZ, payment(NAIR, "500.01")))
+
+    with caplog.at_level(logging.INFO), pytest.raises(RequestDeniedError):
+        BulkPaymentsService(repository, transactions).create(command)
+
+    assert repository.applied == []
+    assert transactions.outcome == "rolled back"
+    assert caplog.messages == [
+        f"bulk payment denied error_code=insufficient_funds payer={LOPEZ} payments=1 total=500.01"
+    ]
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
```

</details>

<details><summary>Tool result</summary>

```
All checks passed!
44 files already formatted
0 errors, 0 warnings, 0 informations
Success: no issues found in 42 source files
........................................................................ [ 68%]
.................................                                        [100%]
105 passed in 3.07s
```

</details>

### Tool call: Bash · Read shared infrastructure and domain files · 20:21:18

```shell
for f in shared/db shared/dependencies shared/settings shared/exceptions shared/error_handlers main payments/commands payments/infra/orm payments/domain; do echo "=== $f"; cat -n src/tax_dom/$f.py; done | head -620
```

### Tool call: Bash · Check psycopg error classes and read database tests · 20:21:20

```shell
uv run python -c "
from psycopg import errors as e
for n in 'IdleInTransactionSessionTimeout LockNotAvailable QueryCanceled DeadlockDetected AdminShutdown SerializationFailure TooManyConnections TransactionTimeout NumericValueOutOfRange ReadOnlySqlTransaction'.split():
    c=getattr(e,n,None); print(n, c and [b.__name__ for b in c.__mro__[1:3]])
"; cat tests/shared/test_db.py; sed -n 30,110p README.md
```

<details><summary>Tool result</summary>

```
=== shared/db
     1	from sqlalchemy import Engine, MetaData, create_engine
     2	from sqlalchemy.orm import DeclarativeBase
     3	
     4	from tax_dom.shared.settings import Settings
     5	
     6	
     7	class Base(DeclarativeBase):
     8	    """Base of all ORM rows; explicit constraint names keep migrations reversible."""
     9	
    10	    metadata = MetaData(
    11	        naming_convention={
    12	            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    13	            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    14	            "ck": "ck_%(table_name)s_%(constraint_name)s",
    15	            "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    16	            "pk": "pk_%(table_name)s",
    17	        }
    18	    )
    19	
    20	
    21	def build_engine(settings: Settings) -> Engine:
    22	    """Create the process-wide engine; timeouts apply to every connection it opens."""
    23	    server_options = {
    24	        "lock_timeout": settings.db_lock_timeout_ms,
    25	        "statement_timeout": settings.db_statement_timeout_ms,
    26	        "idle_in_transaction_session_timeout": settings.db_idle_in_transaction_timeout_ms,
    27	    }
    28	    return create_engine(
    29	        str(settings.database_url),
    30	        # Statement parameters contain payment descriptions: keep them out of error messages.
    31	        hide_parameters=True,
    32	        pool_pre_ping=True,
    33	        pool_size=settings.db_pool_size,
    34	        max_overflow=settings.db_max_overflow,
    35	        pool_timeout=settings.db_pool_timeout_seconds,
    36	        connect_args={
    37	            "connect_timeout": settings.db_connect_timeout_seconds,
    38	            "options": " ".join(f"-c {name}={value}" for name, value in server_options.items()),
    39	        },
    40	    )
=== shared/dependencies
     1	from collections.abc import Iterator
     2	from typing import Annotated
     3	
     4	from fastapi import Depends, Request
     5	from sqlalchemy.orm import Session, sessionmaker
     6	
     7	
     8	def get_session(request: Request) -> Iterator[Session]:
     9	    """Yield one session per request; anything not committed by a service is rolled back.
    10	
    11	    The session is closed only after the response has been validated, which needs a free thread.
    12	    Commit or roll back before returning, reads included: otherwise finished requests keep their
    13	    connections while waiting for threads that are themselves waiting for a connection.
    14	    """
    15	    session_factory: sessionmaker[Session] = request.app.state.session_factory
    16	    with session_factory() as session:
    17	        yield session
    18	
    19	
    20	type SessionDep = Annotated[Session, Depends(get_session)]
=== shared/settings
     1	from functools import lru_cache
     2	from typing import Annotated
     3	
     4	from pydantic import Field, PositiveInt, UrlConstraints
     5	from pydantic.networks import PostgresDsn
     6	from pydantic_settings import BaseSettings, SettingsConfigDict
     7	
     8	# SQLAlchemy maps a bare "postgresql://" to psycopg2, which is not installed.
     9	type PsycopgDsn = Annotated[PostgresDsn, UrlConstraints(allowed_schemes=["postgresql+psycopg"])]
    10	
    11	
    12	class Settings(BaseSettings):
    13	    """Process configuration, read from environment variables and validated at startup."""
    14	
    15	    # The database URL carries a password: keep it out of validation errors.
    16	    model_config = SettingsConfigDict(frozen=True, hide_input_in_errors=True)
    17	
    18	    database_url: PsycopgDsn = Field(repr=False)
    19	
    20	    # Per worker process: instances * workers * (pool_size + max_overflow) must stay
    21	    # below max_connections of the database.
    22	    db_pool_size: PositiveInt = 10
    23	    db_max_overflow: Annotated[int, Field(ge=0)] = 0
    24	    db_pool_timeout_seconds: PositiveInt = 5
    25	    db_connect_timeout_seconds: PositiveInt = 5
    26	
    27	    # Zero would disable a timeout in PostgreSQL, hence the positive types.
    28	    db_lock_timeout_ms: PositiveInt = 2_000
    29	    db_statement_timeout_ms: PositiveInt = 5_000
    30	    db_idle_in_transaction_timeout_ms: PositiveInt = 10_000
    31	
    32	
    33	@lru_cache
    34	def get_settings() -> Settings:
    35	    return Settings.model_validate({})
=== shared/exceptions
     1	from collections.abc import Mapping
     2	
     3	
     4	class AppError(Exception):
     5	    """Base class for expected failures that are reported to the client."""
     6	
     7	    def __init__(
     8	        self, *, error_code: str, message: str, details: Mapping[str, object] | None = None
     9	    ) -> None:
    10	        super().__init__(message)
    11	        self.error_code = error_code
    12	        self.message = message
    13	        self.details = dict(details or {})
    14	
    15	
    16	class RequestDeniedError(AppError):
    17	    """The request is well-formed but cannot be fulfilled; nothing was applied."""
=== shared/error_handlers
     1	import logging
     2	from collections.abc import Mapping
     3	from http import HTTPStatus
     4	
     5	from fastapi import FastAPI, Request
     6	from fastapi.encoders import jsonable_encoder
     7	from fastapi.exceptions import RequestValidationError
     8	from fastapi.responses import JSONResponse
     9	from psycopg import errors as pg_errors
    10	from pydantic import BaseModel, ConfigDict
    11	from sqlalchemy.exc import OperationalError
    12	from sqlalchemy.exc import TimeoutError as PoolTimeoutError
    13	from starlette.exceptions import HTTPException
    14	
    15	from tax_dom.shared.exceptions import RequestDeniedError
    16	
    17	logger = logging.getLogger(__name__)
    18	
    19	# PostgreSQL rolled the transaction back, so repeating the request is safe.
    20	_ROLLED_BACK_BY_DATABASE = (
    21	    pg_errors.LockNotAvailable,
    22	    pg_errors.QueryCanceled,
    23	    pg_errors.DeadlockDetected,
    24	)
    25	
    26	
    27	class ErrorDTO(BaseModel):
    28	    """The only error body the API returns, whatever the status code."""
    29	
    30	    model_config = ConfigDict(frozen=True)
    31	
    32	    error_code: str
    33	    message: str
    34	    details: dict[str, object]
    35	
    36	
    37	def register_error_handlers(app: FastAPI) -> None:
    38	    app.exception_handler(RequestDeniedError)(_handle_request_denied)
    39	    app.exception_handler(RequestValidationError)(_handle_invalid_request)
    40	    app.exception_handler(HTTPException)(_handle_http_exception)
    41	    app.exception_handler(PoolTimeoutError)(_handle_database_failure)
    42	    app.exception_handler(OperationalError)(_handle_database_failure)
    43	    app.exception_handler(Exception)(_handle_unexpected_error)
    44	
    45	
    46	def _error_response(
    47	    status: int,
    48	    *,
    49	    error_code: str,
    50	    message: str,
    51	    details: Mapping[str, object] | None = None,
    52	    headers: Mapping[str, str] | None = None,
    53	) -> JSONResponse:
    54	    body = ErrorDTO(error_code=error_code, message=message, details=dict(details or {}))
    55	    return JSONResponse(jsonable_encoder(body), status_code=status, headers=headers)
    56	
    57	
    58	def _handle_request_denied(_: Request, exc: RequestDeniedError) -> JSONResponse:
    59	    return _error_response(
    60	        HTTPStatus.UNPROCESSABLE_ENTITY,
    61	        error_code=exc.error_code,
    62	        message=exc.message,
    63	        details=exc.details,
    64	    )
    65	
    66	
    67	def _handle_invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
    68	    # Only these fields: "input" would echo client data back and "ctx" may not be serializable.
    69	    errors = [
    70	        {"location": list(error["loc"]), "type": error["type"], "message": error["msg"]}
    71	        for error in exc.errors()
    72	    ]
    73	    return _malformed_request_response({"errors": errors})
    74	
    75	
    76	def _malformed_request_response(details: Mapping[str, object] | None = None) -> JSONResponse:
    77	    return _error_response(
    78	        HTTPStatus.UNPROCESSABLE_ENTITY,
    79	        error_code="invalid_request",
    80	        message="The request is malformed.",
    81	        details=details,
    82	    )
    83	
    84	
    85	def _handle_http_exception(_: Request, exc: HTTPException) -> JSONResponse:
    86	    """Cover errors raised by the framework itself, such as 404 and 405."""
    87	    if exc.status_code == HTTPStatus.BAD_REQUEST:
    88	        # FastAPI answers 400 to some unparsable bodies (such as invalid UTF-8) and 422 to
    89	        # others; our contract has a single status for a malformed request.
    90	        return _malformed_request_response()
    91	    is_standard = exc.status_code in HTTPStatus
    92	    return _error_response(
    93	        exc.status_code,
    94	        error_code=HTTPStatus(exc.status_code).name.lower() if is_standard else "http_error",
    95	        message=str(exc.detail),
    96	        headers=exc.headers,
    97	    )
    98	
    99	
   100	def _handle_database_failure(_: Request, exc: OperationalError | PoolTimeoutError) -> JSONResponse:
   101	    logger.warning("database failure: %s", exc)
   102	    if isinstance(exc, PoolTimeoutError) or isinstance(exc.orig, _ROLLED_BACK_BY_DATABASE):
   103	        return _error_response(
   104	            HTTPStatus.SERVICE_UNAVAILABLE,
   105	            error_code="database_busy",
   106	            message="The service is busy. Nothing was applied, the request can be repeated.",
   107	        )
   108	    # The connection may have been lost during COMMIT, so we must not claim either outcome.
   109	    return _error_response(
   110	        HTTPStatus.SERVICE_UNAVAILABLE,
   111	        error_code="database_unavailable",
   112	        message="The database is unavailable. It is unknown whether the request was applied.",
   113	    )
   114	
   115	
   116	def _handle_unexpected_error(_: Request, __: Exception) -> JSONResponse:
   117	    # Starlette re-raises the exception after responding, so the server logs the traceback.
   118	    return _error_response(
   119	        HTTPStatus.INTERNAL_SERVER_ERROR,
   120	        error_code="internal_error",
   121	        message="Unexpected server error.",
   122	    )
=== main
     1	import logging
     2	from collections.abc import AsyncGenerator
     3	from contextlib import asynccontextmanager
     4	
     5	from anyio.to_thread import current_default_thread_limiter
     6	from fastapi import FastAPI
     7	from sqlalchemy.orm import sessionmaker
     8	
     9	from tax_dom.payments.api import router as payments_router
    10	from tax_dom.shared.db import build_engine
    11	from tax_dom.shared.error_handlers import register_error_handlers
    12	from tax_dom.shared.settings import Settings, get_settings
    13	
    14	
    15	def create_app(settings: Settings | None = None) -> FastAPI:
    16	    """Build the application; run it with ``uvicorn --factory tax_dom.main:create_app``."""
    17	    app_settings = settings or get_settings()
    18	    # Uvicorn configures only its own loggers; without this, INFO records of ours are dropped.
    19	    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    20	
    21	    @asynccontextmanager
    22	    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    23	        # Handlers run in this thread pool and each needs at most one connection. With more
    24	        # threads than connections the surplus would only wait for the pool and time out.
    25	        # This holds only if a handler ends its transaction before returning: FastAPI validates
    26	        # the response in the same pool, while the session is still open.
    27	        current_default_thread_limiter().total_tokens = (
    28	            app_settings.db_pool_size + app_settings.db_max_overflow
    29	        )
    30	        engine = build_engine(app_settings)
    31	        app.state.session_factory = sessionmaker(engine, expire_on_commit=False)
    32	        try:
    33	            yield
    34	        finally:
    35	            engine.dispose()
    36	
    37	    app = FastAPI(title="Firm Payments", version="0.1.0", lifespan=lifespan)
    38	    register_error_handlers(app)
    39	    app.include_router(payments_router)
    40	    return app
=== payments/commands
     1	from collections.abc import Sized
     2	from typing import Annotated
     3	from uuid import UUID
     4	
     5	from pydantic import (
     6	    AfterValidator,
     7	    BaseModel,
     8	    BeforeValidator,
     9	    ConfigDict,
    10	    Field,
    11	    WithJsonSchema,
    12	)
    13	
    14	from tax_dom.payments.money import AMOUNT_PATTERN, parse_amount
    15	
    16	# Not in the brief: keeps the locks on other firms short.
    17	MAX_PAYMENTS = 1000
    18	MAX_DESCRIPTION_LENGTH = 1000
    19	
    20	
    21	def _without_nul(value: str) -> str:
    22	    """Reject the one character that JSON can express but PostgreSQL cannot store."""
    23	    if "\x00" in value:
    24	        raise ValueError("must not contain NUL characters")
    25	    return value
    26	
    27	
    28	def _within_payment_limit(value: object) -> object:
    29	    """Check the length before the items: otherwise every invalid item is reported.
    30	
    31	    A small body with a long list of invalid items would then produce a huge response.
    32	    """
    33	    if isinstance(value, Sized) and len(value) > MAX_PAYMENTS:
    34	        raise ValueError(f"must contain at most {MAX_PAYMENTS} payments")
    35	    return value
    36	
    37	
    38	class PaymentCommand(BaseModel):
    39	    """One payment to one firm."""
    40	
    41	    model_config = ConfigDict(frozen=True)
    42	
    43	    # Parsed to cents once, here; the schema still documents the string the client sends.
    44	    amount_cents: Annotated[
    45	        int,
    46	        BeforeValidator(parse_amount),
    47	        WithJsonSchema(
    48	            {
    49	                "type": "string",
    50	                "pattern": AMOUNT_PATTERN,
    51	                "description": "Positive amount in US dollars with at most 2 decimal places.",
    52	            }
    53	        ),
    54	    ] = Field(alias="amount")
    55	    payee_firm_uuid: UUID
    56	    description: Annotated[
    57	        str, Field(max_length=MAX_DESCRIPTION_LENGTH), AfterValidator(_without_nul)
    58	    ]
    59	
    60	
    61	class CreateBulkPaymentCommand(BaseModel):
    62	    """Request body: payments of a single firm that are applied together or not at all."""
    63	
    64	    model_config = ConfigDict(
    65	        frozen=True,
    66	        json_schema_extra={
    67	            "example": {
    68	                "payer_firm_uuid": "3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41",
    69	                "payments": [
    70	                    {
    71	                        "amount": "1200.75",
    72	                        "payee_firm_uuid": "8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10",
    73	                        "description": "Bookkeeping cleanup, 3 clients",
    74	                    }
    75	                ],
    76	            }
    77	        },
    78	    )
    79	
    80	    payer_firm_uuid: UUID
    81	    payments: Annotated[
    82	        tuple[PaymentCommand, ...],
    83	        Field(min_length=1, max_length=MAX_PAYMENTS),
    84	        BeforeValidator(_within_payment_limit),
    85	    ]
    86	
    87	    @property
    88	    def total_cents(self) -> int:
    89	        return sum(payment.amount_cents for payment in self.payments)
=== payments/infra/orm
     1	from datetime import datetime
     2	
     3	from sqlalchemy import (
     4	    BigInteger,
     5	    CheckConstraint,
     6	    DateTime,
     7	    ForeignKey,
     8	    ForeignKeyConstraint,
     9	    Identity,
    10	    Text,
    11	    UniqueConstraint,
    12	    func,
    13	)
    14	from sqlalchemy.orm import Mapped, mapped_column
    15	
    16	from tax_dom.shared.db import Base
    17	
    18	
    19	class FirmRow(Base):
    20	    __tablename__ = "firms"
    21	    __table_args__ = (
    22	        CheckConstraint("balance_cents >= 0", name="balance_not_negative"),
    23	        # Requests are looked up by the canonical form, so any other spelling is unreachable.
    24	        CheckConstraint(
    25	            "uuid ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'",
    26	            name="uuid_canonical",
    27	        ),
    28	    )
    29	
    30	    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    31	    name: Mapped[str] = mapped_column(Text)
    32	    balance_cents: Mapped[int] = mapped_column(BigInteger)
    33	    uuid: Mapped[str] = mapped_column(Text, unique=True)
    34	
    35	
    36	class BulkPaymentRow(Base):
    37	    """One applied request; denied requests are not stored."""
    38	
    39	    __tablename__ = "bulk_payments"
    40	    __table_args__ = (
    41	        # NULL keys are distinct, so requests without a key never conflict.
    42	        UniqueConstraint("payer_firm_id", "idempotency_key"),
    43	        # Redundant on its own: the target of the composite foreign key in payments.
    44	        UniqueConstraint("id", "payer_firm_id"),
    45	        CheckConstraint("total_cents > 0", name="total_positive"),
    46	        CheckConstraint(
    47	            "(idempotency_key IS NULL) = (request_hash IS NULL)", name="key_with_request_hash"
    48	        ),
    49	        CheckConstraint(
    50	            "char_length(idempotency_key) BETWEEN 1 AND 255", name="idempotency_key_length"
    51	        ),
    52	        CheckConstraint("request_hash ~ '^[0-9a-f]{64}$'", name="request_hash_is_sha256"),
    53	    )
    54	
    55	    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    56	    payer_firm_id: Mapped[int] = mapped_column(ForeignKey("firms.id"))
    57	    total_cents: Mapped[int] = mapped_column(BigInteger)
    58	    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    59	    idempotency_key: Mapped[str | None] = mapped_column(Text)
    60	    request_hash: Mapped[str | None] = mapped_column(Text)
    61	
    62	
    63	class PaymentRow(Base):
    64	    __tablename__ = "payments"
    65	    __table_args__ = (
    66	        # Keeps the order of the request and serves as the index for reading it back.
    67	        UniqueConstraint("bulk_payment_id", "position"),
    68	        # The payer of a payment is always the payer of its request.
    69	        ForeignKeyConstraint(
    70	            ["bulk_payment_id", "payer_firm_id"],
    71	            ["bulk_payments.id", "bulk_payments.payer_firm_id"],
    72	        ),
    73	        CheckConstraint("amount_cents > 0", name="amount_positive"),
    74	        CheckConstraint("payer_firm_id <> payee_firm_id", name="payer_is_not_payee"),
    75	        CheckConstraint("position >= 0", name="position_not_negative"),
    76	    )
    77	
    78	    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    79	    bulk_payment_id: Mapped[int]
    80	    position: Mapped[int]
    81	    payer_firm_id: Mapped[int] = mapped_column(ForeignKey("firms.id"))
    82	    payee_firm_id: Mapped[int] = mapped_column(ForeignKey("firms.id"))
    83	    amount_cents: Mapped[int] = mapped_column(BigInteger)
    84	    description: Mapped[str] = mapped_column(Text)
=== payments/domain
     1	"""Rules that decide whether a bulk payment is applied and how it moves money."""
     2	
     3	from collections import Counter
     4	from collections.abc import Iterable, Mapping
     5	from dataclasses import dataclass
     6	from datetime import datetime
     7	from enum import StrEnum
     8	from uuid import UUID
     9	
    10	from tax_dom.payments.commands import CreateBulkPaymentCommand
    11	from tax_dom.payments.money import format_amount
    12	from tax_dom.shared.exceptions import RequestDeniedError
    13	
    14	
    15	class DenialReason(StrEnum):
    16	    SELF_PAYMENT = "self_payment"
    17	    UNKNOWN_FIRM = "unknown_firm"
    18	    INSUFFICIENT_FUNDS = "insufficient_funds"
    19	
    20	
    21	@dataclass(frozen=True, slots=True)
    22	class Firm:
    23	    id: int
    24	    uuid: UUID
    25	    balance_cents: int
    26	
    27	
    28	@dataclass(frozen=True, slots=True)
    29	class Settlement:
    30	    """Money movement of an accepted request: the debit equals the sum of the credits."""
    31	
    32	    payer: Firm
    33	    payee_ids: Mapping[UUID, int]
    34	    total_cents: int
    35	    credits_cents: Mapping[UUID, int]
    36	
    37	
    38	@dataclass(frozen=True, slots=True)
    39	class Payment:
    40	    id: int
    41	    payee_firm_uuid: UUID
    42	    amount_cents: int
    43	    description: str
    44	
    45	
    46	@dataclass(frozen=True, slots=True)
    47	class BulkPayment:
    48	    """An applied request; payments keep the order of the request."""
    49	
    50	    id: int
    51	    created_at: datetime
    52	    payer_firm_uuid: UUID
    53	    total_cents: int
    54	    payments: tuple[Payment, ...]
    55	
    56	
    57	def settle(command: CreateBulkPaymentCommand, firms: Iterable[Firm]) -> Settlement:
    58	    """Accept the request as a whole or raise ``RequestDeniedError``.
    59	
    60	    ``firms`` are the firms of the request that exist. Their rows must be locked by the caller:
    61	    a balance read without a lock may already be spent by another request.
    62	    """
    63	    credits_cents: Counter[UUID] = Counter()
    64	    for payment in command.payments:
    65	        credits_cents[payment.payee_firm_uuid] += payment.amount_cents
    66	
    67	    payer_uuid = command.payer_firm_uuid
    68	    if payer_uuid in credits_cents:
    69	        raise RequestDeniedError(
    70	            error_code=DenialReason.SELF_PAYMENT, message="A firm cannot pay itself."
    71	        )
    72	
    73	    firms_by_uuid = {firm.uuid: firm for firm in firms}
    74	    unknown = [uuid for uuid in (payer_uuid, *credits_cents) if uuid not in firms_by_uuid]
    75	    if unknown:
    76	        raise RequestDeniedError(
    77	            error_code=DenialReason.UNKNOWN_FIRM,
    78	            message="Some firms of the request do not exist.",
    79	            details={"firm_uuids": [str(uuid) for uuid in unknown]},
    80	        )
    81	
    82	    payer = firms_by_uuid[payer_uuid]
    83	    total_cents = command.total_cents
    84	    if payer.balance_cents < total_cents:
    85	        # The balance itself is left out: error bodies tend to end up in third-party logs.
    86	        raise RequestDeniedError(
    87	            error_code=DenialReason.INSUFFICIENT_FUNDS,
    88	            message="The balance does not cover all payments of the request.",
    89	            details={"required_amount": format_amount(total_cents)},
    90	        )
    91	    return Settlement(
    92	        payer=payer,
    93	        payee_ids={uuid: firms_by_uuid[uuid].id for uuid in credits_cents},
    94	        total_cents=total_cents,
    95	        credits_cents=credits_cents,
    96	    )
```

</details>

<details><summary>Tool result</summary>

```
IdleInTransactionSessionTimeout ['InternalError', 'DatabaseError']
LockNotAvailable ['OperationalError', 'DatabaseError']
QueryCanceled ['OperationalError', 'DatabaseError']
DeadlockDetected ['OperationalError', 'DatabaseError']
AdminShutdown ['OperationalError', 'DatabaseError']
SerializationFailure ['OperationalError', 'DatabaseError']
TooManyConnections ['OperationalError', 'DatabaseError']
TransactionTimeout ['InternalError', 'DatabaseError']
NumericValueOutOfRange ['DataError', 'DatabaseError']
ReadOnlySqlTransaction ['InternalError', 'DatabaseError']
import pytest
from anyio.to_thread import current_default_thread_limiter
from fastapi.testclient import TestClient
from sqlalchemy import text

from tax_dom.main import create_app
from tax_dom.shared.dependencies import SessionDep
from tax_dom.shared.settings import Settings


@pytest.mark.parametrize(
    ("option", "expected"),
    [
        ("lock_timeout", "2s"),
        ("statement_timeout", "5s"),
        ("idle_in_transaction_session_timeout", "10s"),
    ],
)
def test_request_session_applies_database_timeouts(
    settings: Settings, option: str, expected: str
) -> None:
    app = create_app(settings)

    @app.get("/probe")
    def probe(session: SessionDep) -> str:  # pyright: ignore[reportUnusedFunction] - route
        value: str = session.execute(
            text("SELECT current_setting(:option)"), {"option": option}
        ).scalar_one()
        return value

    with TestClient(app) as client:
        response = client.get("/probe")

    assert response.json() == expected


def test_handler_threads_do_not_exceed_connection_pool(database_url: str) -> None:
    app = create_app(
        Settings.model_validate(
            {"database_url": database_url, "db_pool_size": 3, "db_max_overflow": 1}
        )
    )

    @app.get("/probe")
    async def probe() -> float:  # pyright: ignore[reportUnusedFunction] - route
        return current_default_thread_limiter().total_tokens

    with TestClient(app) as client:
        response = client.get("/probe")

    assert response.json() == 4
not deadlock either, because every request locks firms in the same order. The price is that
simultaneous payments to one popular firm wait for each other.

The code is split into thin layers: the rules (`domain.py`) are pure functions, the service owns
the transaction, and SQL is isolated in `infra/`. That is a lot of structure for one endpoint, but
the rules can be tested without a database and the locking code can be reviewed in one place.

## Assumptions

- All balances live in our own database, so one database transaction is enough: there are no
  external payment providers to coordinate with.
- The brief does not mention access control. Moving money for anyone who knows a firm's UUID
  felt wrong, so each firm has its own API key and can only pay from its own balance.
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

## Possible improvements

- **Store denied requests.** They matter for support and auditing (who tried to pay whom, and
  why it was refused), so they deserve a place in the database and not only in the logs. The
  brief does not ask for it, so we left it out: a denied request rolls back and is only logged.
- Issue, rotate and revoke API keys; add users and roles.
- Keep a double-entry ledger, so that every balance can be derived from its history.
- Add metrics, tracing, rate limiting and a limit on the size of a request body.
```

</details>

### Tool call: Bash · Probe transaction, locking and failure behaviour on a temporary Postgres · 20:21:42

```shell
S=/private/tmp/claude-501/s/903282043650/scratchpad; mkdir -p $S; cat > $S/probe.py <<'E'
import logging, sys, time, uuid
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
sys.path.insert(0, "/Users/nikitarozkov/PycharmProjects/tax_dom")
from alembic import command as alc
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text, event, NullPool
from sqlalchemy.orm import Session
from testcontainers.community.postgres import PostgresContainer
from tests.conftest import build_alembic_config
from tests.payments.sample import *
from tax_dom.main import create_app
from tax_dom.shared.settings import Settings
import tax_dom.payments.service as svc
from tax_dom.payments.infra.repository import PostgreSQLPaymentsRepository as Repo

class Cap(logging.Handler):
    def __init__(s): super().__init__(); s.m=[]
    def emit(s,r): s.m.append(r.getMessage())
cap=Cap(); logging.getLogger("tax_dom").addHandler(cap)

with PostgresContainer("postgres:17-alpine", driver="psycopg") as pg:
    url=pg.get_connection_url(); alc.upgrade(build_alembic_config(url),"head")
    db=create_engine(url,poolclass=NullPool)
    def reset(n=0):
        with db.begin() as c:
            c.execute(text("TRUNCATE firms,bulk_payments,payments,api_keys RESTART IDENTITY"))
            c.execute(text("INSERT INTO firms(name,balance_cents,uuid) VALUES(:u,:b,:u)"),[{"u":u,"b":b} for u,b in BALANCES.items()])
            if n: c.execute(text("INSERT INTO firms(name,balance_cents,uuid) VALUES(:u,0,:u)"),[{"u":u} for u in extra])
    def bal():
        with db.connect() as c: return {r.uuid:r.balance_cents for r in c.execute(text("SELECT uuid,balance_cents FROM firms"))}
    def cnt():
        with db.connect() as c: return c.execute(text("SELECT count(*) FROM bulk_payments")).scalar_one()
    extra=[str(uuid.uuid4()) for _ in range(1000)]
    def app(**k): return create_app(Settings.model_validate({"database_url":url,**k}))
    def show(name,r):
        print(name, r.status_code, r.json().get("error_code"), "| bulk rows", cnt(), "| unchanged", {k:bal()[k] for k in BALANCES}==BALANCES)

    reset(); 
    with TestClient(app(db_idle_in_transaction_timeout_ms=300),raise_server_exceptions=False) as c:
        orig=svc.settle
        def slow(*a): time.sleep(1); return orig(*a)
        svc.settle=slow; cap.m.clear()
        show("idle-in-tx:", c.post("/bulk-payments",json=SAMPLE_REQUEST)); print("  app log:", [m[:150] for m in cap.m])
        svc.settle=orig

    reset(1)
    big=bulk_payment(PINECREST,*[payment(u,"1") for u in extra])
    with TestClient(app(db_lock_timeout_ms=100),raise_server_exceptions=False) as c:
        with db.begin() as o:
            o.execute(text("SELECT 1 FROM firms WHERE uuid=:u FOR UPDATE"),{"u":PINECREST}); cap.m.clear()
            r=c.post("/bulk-payments",json=big)
        print("lock timeout, 1000 payees:",r.status_code,"log records",len(cap.m),"bytes",[len(m) for m in cap.m],"payer in log",any(PINECREST in m for m in cap.m))
        t=time.time(); r=c.post("/bulk-payments",json=big); print("1000 distinct payees:",r.status_code,round(time.time()-t,3),"s")
        n=[]
        event.listen(db.__class__,"before_cursor_execute",lambda conn,cur,s,p,ctx,m:n.append(s[:40]))
        c.post("/bulk-payments",json=big); print("statements:",[x for x in n])

    for when in ("before","after"):
        reset(); oc=Session.commit
        from sqlalchemy.dialects.postgresql.psycopg import PGDialect_psycopg as D
        real=D.do_commit
        def dc(self,conn):
            pid=getattr(conn,"driver_connection",conn).info.backend_pid
            if when=="after": real(self,conn)
            with create_engine(url,poolclass=NullPool,isolation_level="AUTOCOMMIT").connect() as k: k.execute(text("SELECT pg_terminate_backend(:p)"),{"p":pid})
            time.sleep(.1); D.do_commit=real
            if when=="before": real(self,conn)
            else: conn.execute("SELECT 1")
        with TestClient(app(),raise_server_exceptions=False) as c:
            c.post("/bulk-payments",json=bulk_payment(PINECREST,payment(NAIR,"-1")))
            D.do_commit=dc; cap.m.clear()
            show(f"killed {when} commit:",c.post("/bulk-payments",json=SAMPLE_REQUEST)); D.do_commit=real
            print("  app log:",[m[:160] for m in cap.m], "payer in log",any(PINECREST in m for m in cap.m))

    reset(); A=app(); B=app()
    with TestClient(A) as a, TestClient(B) as b, ThreadPoolExecutor(20) as ex:
        req=bulk_payment(LOPEZ,payment(NAIR,"100"))
        rs=[f.result() for f in [ex.submit((a,b)[i%2].post,"/bulk-payments",json=req) for i in range(40)]]
        print("double spend:",Counter(r.status_code for r in rs),bal()[LOPEZ])
        reset()
        r1=bulk_payment(PINECREST,payment(NAIR,"1"),payment(LOPEZ,"1")); r2=bulk_payment(NAIR,payment(LOPEZ,"1"),payment(PINECREST,"1"))
        rs=[f.result() for f in [ex.submit((a,b)[i%2].post,"/bulk-payments",json=(r1,r2)[i//2%2]) for i in range(300)]]
        print("opposite:",Counter(r.status_code for r in rs),"sum kept",sum(bal().values())==sum(BALANCES.values()))

    # created_at vs commit order
    reset()
    with TestClient(app()) as c, ThreadPoolExecutor(2) as ex:
        o=db.connect(); tx=o.begin(); o.execute(text("SELECT 1 FROM firms WHERE uuid=:u FOR UPDATE"),{"u":PINECREST})
        f=ex.submit(c.post,"/bulk-payments",json=SAMPLE_REQUEST); time.sleep(1); 
        now=o.execute(text("SELECT clock_timestamp()")).scalar_one(); tx.rollback(); o.close()
        print("created_at",f.result().json()["created_at"],"lock released at",now)
    with db.connect() as c:
        c.execute(text("SET enable_seqscan=off"))
        for r in c.execute(text("EXPLAIN SELECT id FROM firms WHERE uuid IN ('a','b') ORDER BY id FOR UPDATE")): print("  ",r[0])
E
cd /Users/nikitarozkov/PycharmProjects/tax_dom && PYTHONDONTWRITEBYTECODE=1 uv run python $S/probe.py 2>$S/err.txt; tail -5 $S/err.txt | cut -c1-600; git status --short
```

<details><summary>Tool result</summary>

```
idle-in-tx: 500 internal_error | bulk rows 0 | unchanged True
  app log: []
lock timeout, 1000 payees: 503 log records 1 bytes [25298] payer in log False
1000 distinct payees: 201 0.119 s
statements: ['SELECT firms.id, firms.uuid, firms.balan', 'UPDATE firms SET balance_cents=(firms.ba', 'INSERT INTO bulk_payments (payer_firm_id', 'INSERT INTO payments (bulk_payment_id, p']
killed before commit: 503 database_unavailable | bulk rows 0 | unchanged True
  app log: ['database failure: (psycopg.errors.AdminShutdown) terminating connection due to administrator command\n(Background on this error at: https://sqlalche.me/e/21/e3q8'] payer in log False
killed after commit: 503 database_unavailable | bulk rows 1 | unchanged False
  app log: ['database failure: (psycopg.errors.AdminShutdown) terminating connection due to administrator command\n(Background on this error at: https://sqlalche.me/e/21/e3q8'] payer in log False
double spend: Counter({<HTTPStatus.UNPROCESSABLE_CONTENT: 422>: 35, 201: 5}) 0
opposite: Counter({201: 300}) sum kept True
created_at 2026-12-22T20:21:51.366807Z lock released at 2026-12-22 20:21:52.362584+00:00
   LockRows  (cost=9.52..9.54 rows=2 width=10)
     ->  Sort  (cost=9.52..9.52 rows=2 width=10)
           Sort Key: id
           ->  Bitmap Heap Scan on firms  (cost=4.17..9.51 rows=2 width=10)
                 Recheck Cond: (uuid = ANY ('{a,b}'::text[]))
                 ->  Bitmap Index Scan on uq_firms_uuid  (cost=0.00..4.17 rows=2 width=0)
                       Index Cond: (uuid = ANY ('{a,b}'::text[]))
2026-12-22 21:21:51,322 INFO httpx2 HTTP Request: POST http://testserver/bulk-payments "HTTP/1.1 201 Created"
2026-12-22 21:21:51,324 INFO tax_dom.payments.service bulk payment applied id=300 payer=e5f18b3c-2a9d-4c07-8e6b-1d4a7f9c3b25 payments=2 total=2.00
2026-12-22 21:21:51,324 INFO httpx2 HTTP Request: POST http://testserver/bulk-payments "HTTP/1.1 201 Created"
2026-12-22 21:21:52,380 INFO tax_dom.payments.service bulk payment applied id=1 payer=3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41 payments=3 total=13251.25
2026-12-22 21:21:52,381 INFO httpx2 HTTP Request: POST http://testserver/bulk-payments "HTTP/1.1 201 Created"
```

</details>

## Claude · 20:22:13

## Ревью `feat/bulk-payment-endpoint`

**Вердикт:** блокировки и граница транзакции сделаны правильно, ошибок с деньгами я не нашёл. До слияния исправил бы пункты 1–3: они касаются обработки сбоев и тестов. В репозитории ничего не менял.

`ruff`, `pyright` и `mypy` чистые, 105 тестов проходят. Дополнительно я прогнал сценарии ниже на временном Postgres 17.

### Блокировки и транзакция: что проверено

| Сценарий | Результат |
|---|---|
| План `lock_firms` | `LockRows` стоит над `Sort (id)`, строки блокируются в порядке `id` |
| Два экземпляра приложения, 40 параллельных платежей, денег хватает на 5 | ровно 5 ответов 201, остальные 422, баланс 0 |
| 300 встречных запросов A→B и B→A | все 201, дедлоков нет, сумма балансов сохранилась |
| Соединение убито до commit | 503 `database_unavailable`, следов в БД нет |
| Соединение убито сразу после commit | 503 `database_unavailable`, деньги переведены: ответ честно говорит, что исход неизвестен |
| 1000 разных получателей | 4 SQL-запроса, около 0,12 с |

- Баланс читается только под блокировкой.
- Commit происходит до формирования ответа и до записи об успехе в лог.
- При отказе соединение возвращается в пул сразу.
- Core не импортирует SQLAlchemy и FastAPI.

### Стоит исправить до слияния

**1. При 503 в логе нет плательщика и суммы** (`service.py:26`, `error_handlers.py:101`)
- Сервис логирует только успех и `RequestDeniedError`. При сбое БД остаётся строка `database failure: ...` без UUID, числа платежей и суммы.
- Это нарушает правило «одна строка на запрос». Хуже всего это при `database_unavailable`: исход неизвестен, а чей это был платёж, по логу не понять.
- **Как исправить:** завести `outcome = "failed"` до `try`, менять его при успехе и отказе, а строку писать в `finally`. Ловить `Exception` и импортировать SQLAlchemy в core не придётся.

**2. `idle_in_transaction_session_timeout` даёт 500 вместо 503** (`error_handlers.py:20,42`)
- В psycopg `IdleInTransactionSessionTimeout` наследует `InternalError`, а не `OperationalError`, поэтому обработчик его не видит. Воспроизвёл: 500 `internal_error`, в БД ничего не изменилось.
- Случай редкий, деньгам не угрожает, но это один из трёх наших таймаутов, и транзакция при нём точно откатилась.
- **Как исправить:** добавить класс в `_ROLLED_BACK_BY_DATABASE` и регистрировать обработчик на `DBAPIError`. Ошибки не из списка и не `OperationalError` он должен пробрасывать дальше, чтобы они остались 500.

**3. Нет теста на откат после начала записи** (`test_api.py:98`)
- Все случаи в `test_denied_request_changes_nothing` отклоняются **до** первого `UPDATE`. Если кто-то разобьёт транзакцию на две, эти тесты останутся зелёными, хотя инвариант 2 будет нарушен.
- **Как исправить:** тест на реальной БД, где вставка `payments` падает после изменения балансов. Проверить, что балансы прежние, а `bulk_payments` пуста.

### Мелочи

**4. Одна запись о таймауте может занимать 25 КБ** (`error_handlers.py:101`). `str(exc)` содержит весь SQL: при 1000 получателей я получил 25 298 символов. Такие записи пойдут пачкой как раз под нагрузкой. Достаточно логировать `exc.orig`, а для таймаута пула — само исключение.

**5. `created_at` — это начало транзакции, а не момент перевода** (`orm.py:58`). `now()` фиксируется до ожидания блокировки: в проверке время оказалось на секунду раньше её освобождения. Поэтому у платежей одной фирмы порядок по `created_at` может не совпасть с порядком списаний. Можно взять `clock_timestamp()` (нужна миграция) или записать это в README как допущение.

**6. «Средств ровно хватает → 201» проверено только на фейке** (`test_service.py:16`). Сценарий обязательный, и на реальной БД он заодно проверил бы, что `CHECK (balance_cents >= 0)` пропускает ноль.

Тесты гонок в ветке почти отсутствуют, но это этап 6, поэтому замечанием не считаю. Сценарии из таблицы можно перенести туда.
