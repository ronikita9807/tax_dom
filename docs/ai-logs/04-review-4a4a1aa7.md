# Review session `4a4a1aa7-bd99-4613-a17e-42aaad915383`

Times are in UTC.

## User · 20:33:13

<command-name>/clear</command-name>
            <command-message>clear</command-message>
            <command-args></command-args>

## User · 20:33:14

Проведи ревью ветки test/concurrency относительно main по правилам из CLAUDE.md.

### Tool call: Bash · Show branch commits and diff against main · 20:33:17

```shell
git status --short; git log --oneline main..HEAD; git diff --stat main...HEAD; git diff main...HEAD
```

### Tool call: Bash · List files and print the core source code · 20:33:18

```shell
git ls-files | grep -v uv.lock; cat src/tax_dom/payments/service.py src/tax_dom/payments/infra/repository.py src/tax_dom/payments/domain.py src/tax_dom/shared/db.py src/tax_dom/shared/settings.py src/tax_dom/main.py
```

### Tool call: Bash · Print test fixtures, README and project config · 20:33:18

```shell
find tests -name '*.py' -size +0 | xargs wc -l; find tests -name conftest.py -exec cat {} +; cat README.md pyproject.toml
```

<details><summary>Tool result</summary>

```
.gitignore
.python-version
CLAUDE.md
README.md
migrations/env.py
migrations/script.py.mako
migrations/versions/0001_create_payment_tables.py
migrations/versions/0002_use_clock_timestamp.py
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
tests/payments/test_concurrency.py
tests/payments/test_domain.py
tests/payments/test_money.py
tests/payments/test_schema.py
tests/payments/test_service.py
tests/shared/__init__.py
tests/shared/test_db.py
tests/shared/test_error_handlers.py
tests/shared/test_settings.py
tests/test_migrations.py
import logging

from tax_dom.payments.commands import CreateBulkPaymentCommand
from tax_dom.payments.domain import settle
from tax_dom.payments.dto import BulkPaymentDTO
from tax_dom.payments.money import format_amount
from tax_dom.payments.ports import PaymentsRepository, TransactionManager
from tax_dom.shared.exceptions import RequestDeniedError

logger = logging.getLogger(__name__)


class BulkPaymentsService:
    def __init__(self, repository: PaymentsRepository, transactions: TransactionManager) -> None:
        self._repository = repository
        self._transactions = transactions

    def create(self, command: CreateBulkPaymentCommand) -> BulkPaymentDTO:
        """Apply all payments in one transaction or raise ``RequestDeniedError``."""
        firm_uuids = {command.payer_firm_uuid, *(p.payee_firm_uuid for p in command.payments)}
        outcome = "failed"
        try:
            with self._transactions.begin():
                firms = self._repository.lock_firms(firm_uuids)
                settlement = settle(command, firms)
                bulk_payment = self._repository.apply(command, settlement)
            # Set after the block: only now is the transaction committed.
            outcome = f"applied id={bulk_payment.id}"
        except RequestDeniedError as error:
            outcome = f"denied error_code={error.error_code}"
            raise
        finally:
            # Failures too: if the outcome is unknown, the log must tell whose payment it was.
            self._log_outcome(command, outcome)
        return BulkPaymentDTO.from_domain(bulk_payment)

    @staticmethod
    def _log_outcome(command: CreateBulkPaymentCommand, outcome: str) -> None:
        logger.info(
            "bulk payment %s payer=%s payments=%d total=%s",
            outcome,
            command.payer_firm_uuid,
            len(command.payments),
            format_amount(command.total_cents),
        )
from collections.abc import Collection
from uuid import UUID

from sqlalchemy import BigInteger, Integer, column, insert, select, update, values
from sqlalchemy.orm import Session

from tax_dom.payments.commands import CreateBulkPaymentCommand
from tax_dom.payments.domain import BulkPayment, Firm, Payment, Settlement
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

    def apply(self, command: CreateBulkPaymentCommand, settlement: Settlement) -> BulkPayment:
        self._change_balances(settlement)
        bulk_payment = self._session.execute(
            insert(BulkPaymentRow)
            .values(payer_firm_id=settlement.payer.id, total_cents=settlement.total_cents)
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
"""Rules that decide whether a bulk payment is applied and how it moves money."""

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from tax_dom.payments.commands import CreateBulkPaymentCommand
from tax_dom.payments.money import format_amount
from tax_dom.shared.exceptions import RequestDeniedError


class DenialReason(StrEnum):
    SELF_PAYMENT = "self_payment"
    UNKNOWN_FIRM = "unknown_firm"
    INSUFFICIENT_FUNDS = "insufficient_funds"


@dataclass(frozen=True, slots=True)
class Firm:
    id: int
    uuid: UUID
    balance_cents: int


@dataclass(frozen=True, slots=True)
class Settlement:
    """Money movement of an accepted request: the debit equals the sum of the credits."""

    payer: Firm
    payee_ids: Mapping[UUID, int]
    total_cents: int
    credits_cents: Mapping[UUID, int]


@dataclass(frozen=True, slots=True)
class Payment:
    id: int
    payee_firm_uuid: UUID
    amount_cents: int
    description: str


@dataclass(frozen=True, slots=True)
class BulkPayment:
    """An applied request; payments keep the order of the request."""

    id: int
    created_at: datetime
    payer_firm_uuid: UUID
    total_cents: int
    payments: tuple[Payment, ...]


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
4b34630 docs: record the concurrency findings
62da160 test: cover races between two instances and spending the whole balance
 CLAUDE.md                          |  4 +-
 README.md                          |  9 +++-
 tests/payments/test_api.py         |  9 ++++
 tests/payments/test_concurrency.py | 96 ++++++++++++++++++++++++++++++++++++++
 4 files changed, 115 insertions(+), 3 deletions(-)
diff --git a/CLAUDE.md b/CLAUDE.md
index 1084851..4ce488b 100644
--- a/CLAUDE.md
+++ b/CLAUDE.md
@@ -179,7 +179,7 @@ SQLAlchemy: вторая повторяет весь SQL.
 | 3 | Схема БД и миграция | `feat/database-schema` | готово |
 | 4 | Разбор запроса и правила `settle()` | `feat/payment-domain-rules` | готово |
 | 5 | `POST /bulk-payments`: блокировки, транзакция, 201/422/503, лог исхода | `feat/bulk-payment-endpoint` | готово |
-| 6 | Тесты конкуренции | — | |
+| 6 | Тесты конкуренции | `test/concurrency` | на ревью |
 | 7 | API-ключ | — | |
 | 8 | Идемпотентность | — | |
 | 9 | `/health`, Docker Compose, сид, GitHub Actions | — | |
@@ -484,6 +484,8 @@ tests/                      # mirrors src/tax_dom
   мапперы без логики, один сценарий на каждом слое.
 - Чистые функции — unit-тесты без БД. SQL — на **реальном Postgres** (testcontainers),
   не на SQLite. API — `TestClient` + `app.dependency_overrides`.
+- Тест на гонку проверяем намеренной поломкой кода (убрать `FOR UPDATE`, `ORDER BY`): он
+  обязан упасть. Ждём блокировки через `wait_for_blocked_queries`, а не через `sleep`.
 - Тесты, которые делают commit в общую тестовую БД, обязаны очистить за собой таблицы:
   остальные рассчитывают на пустые.
 - Конкурентность проверяется параллельными запросами через отдельные
diff --git a/README.md b/README.md
index b0bfd3f..d2f4cb4 100644
--- a/README.md
+++ b/README.md
@@ -10,7 +10,7 @@ payment is applied, or none is.
 > - [x] Database schema and migration
 > - [x] Request validation and the rules that accept or deny a request
 > - [x] `POST /bulk-payments`: row locks and a single transaction
-> - [ ] Concurrency tests
+> - [x] Concurrency tests
 > - [ ] API keys
 > - [ ] Idempotency key
 > - [ ] Docker Compose, demo data, health check, CI
@@ -34,7 +34,9 @@ simultaneous payments to one popular firm wait for each other.
 prevents double spending, and it would be enough if we only debited the payer. But the same
 transaction credits the payees, and every `UPDATE` keeps its row locked until the commit. If A pays
 B while B pays A, each request would lock its own payer first and then wait for the other one: a
-deadlock. The rows have to be locked in a common order anyway, and once they are, a plain check is
+deadlock. We tried it: with three firms paying each other, almost all of 150 parallel requests
+failed with deadlocks and lock timeouts, while ordered locks let all of them through. The rows
+have to be locked in a common order anyway, and once they are, a plain check is
 enough. `CHECK (balance_cents >= 0)` remains as the last line of defence.
 
 The code is split into thin layers: the rules (`domain.py`) are pure functions, the service owns
@@ -89,6 +91,9 @@ the rules can be tested without a database and the locking code can be reviewed
 - **`now()` is the start of the transaction.** A request that waited for a lock was recorded as
   earlier than the payment it had waited for. `created_at` now uses `clock_timestamp()`, taken
   while the firms are locked, so it follows the real order of transfers.
+- **A race test that could not fail.** The first test of the lock order stayed green without
+  `ORDER BY`, because the sample firms happen to have the same order by id and by UUID. We now
+  check every concurrency test by breaking the code on purpose.
 
 ## Possible improvements
 
diff --git a/tests/payments/test_api.py b/tests/payments/test_api.py
index b2c6041..d25a68b 100644
--- a/tests/payments/test_api.py
+++ b/tests/payments/test_api.py
@@ -74,6 +74,15 @@ def test_largest_request_is_applied(client: TestClient, db: Engine) -> None:
     assert read_balances(db)[NAIR] == BALANCES[NAIR] + 1000
 
 
+def test_request_for_the_whole_balance_is_applied(client: TestClient, db: Engine) -> None:
+    request = bulk_payment(LOPEZ, payment(NAIR, "200"), payment(PINECREST, "300"))
+
+    response = client.post("/bulk-payments", json=request)
+
+    assert response.status_code == 201
+    assert read_balances(db)[LOPEZ] == 0
+
+
 @pytest.mark.parametrize(
     ("request_body", "error_code"),
     [
diff --git a/tests/payments/test_concurrency.py b/tests/payments/test_concurrency.py
new file mode 100644
index 0000000..b9b0ced
--- /dev/null
+++ b/tests/payments/test_concurrency.py
@@ -0,0 +1,96 @@
+"""Races between requests that are served by two instances with separate connection pools."""
+
+from collections import Counter
+from collections.abc import Iterator
+from concurrent.futures import ThreadPoolExecutor
+from typing import Any
+
+import pytest
+from fastapi.testclient import TestClient
+from sqlalchemy import Engine, text
+
+from tax_dom.main import create_app
+from tax_dom.shared.settings import Settings
+from tests.payments.database import count_rows, read_balances, wait_for_blocked_queries
+from tests.payments.sample import BALANCES, LOPEZ, NAIR, PINECREST, bulk_payment, payment
+
+
+@pytest.fixture
+def instances(settings: Settings, db: Engine) -> Iterator[tuple[TestClient, TestClient]]:
+    with TestClient(create_app(settings)) as first, TestClient(create_app(settings)) as second:
+        yield first, second
+
+
+def test_simultaneous_requests_cannot_spend_the_same_money(
+    instances: tuple[TestClient, TestClient], db: Engine
+) -> None:
+    # Lopez has 500.00, enough for five of the twenty requests.
+    request = bulk_payment(LOPEZ, payment(NAIR, "60"), payment(PINECREST, "40"))
+
+    with ThreadPoolExecutor(20) as executor:
+        # All requests are in flight before any of them can read the balance.
+        with db.begin() as gate:
+            gate.execute(text("SELECT id FROM firms FOR UPDATE"))
+            futures = [
+                executor.submit(instances[i % 2].post, "/bulk-payments", json=request)
+                for i in range(20)
+            ]
+            wait_for_blocked_queries(db, 20)
+        responses = [future.result() for future in futures]
+
+    assert Counter(response.status_code for response in responses) == {201: 5, 422: 15}
+    assert read_balances(db) == {
+        LOPEZ: 0,
+        NAIR: BALANCES[NAIR] + 5 * 6_000,
+        PINECREST: BALANCES[PINECREST] + 5 * 4_000,
+    }
+    assert count_rows(db, "bulk_payments") == 5
+    assert count_rows(db, "payments") == 10
+
+
+def test_firms_are_locked_in_id_order_whoever_pays(client: TestClient, db: Engine) -> None:
+    """The order is what prevents deadlocks, so check it directly instead of hoping for a race."""
+    with db.begin() as connection:
+        # Nair gets the lowest id but stays last both by uuid and by position in the table, so
+        # neither an index scan nor a table scan returns the firms in the order of ids.
+        connection.execute(text("UPDATE firms SET id = 0 WHERE uuid = :uuid"), {"uuid": NAIR})
+    request = bulk_payment(LOPEZ, payment(PINECREST, "1"), payment(NAIR, "1"))
+
+    with ThreadPoolExecutor(1) as executor:
+        with db.begin() as other_transaction:
+            other_transaction.execute(
+                text("SELECT id FROM firms WHERE uuid = :uuid FOR UPDATE"), {"uuid": PINECREST}
+            )
+            future = executor.submit(client.post, "/bulk-payments", json=request)
+            wait_for_blocked_queries(db, 1)
+            # Ids are Nair < Pinecrest < Lopez: the request holds Nair and waits for Pinecrest.
+            free = other_transaction.execute(
+                text("SELECT uuid FROM firms WHERE uuid <> :uuid FOR UPDATE SKIP LOCKED"),
+                {"uuid": PINECREST},
+            ).scalars()
+            assert list(free) == [LOPEZ]
+        response = future.result()
+
+    assert response.status_code == 201
+
+
+def test_firms_paying_each_other_do_not_deadlock(
+    instances: tuple[TestClient, TestClient], db: Engine
+) -> None:
+    requests: list[dict[str, Any]] = [
+        bulk_payment(PINECREST, payment(LOPEZ, "1"), payment(NAIR, "2")),
+        bulk_payment(LOPEZ, payment(NAIR, "3"), payment(PINECREST, "1")),
+        bulk_payment(NAIR, payment(PINECREST, "2"), payment(LOPEZ, "3")),
+    ]
+
+    with ThreadPoolExecutor(20) as executor:
+        futures = [
+            executor.submit(instances[i % 2].post, "/bulk-payments", json=requests[i % 3])
+            for i in range(150)
+        ]
+        responses = [future.result() for future in futures]
+
+    assert Counter(response.status_code for response in responses) == {201: 150}
+    # Every firm pays as much as it receives, so any lost update would show here.
+    assert read_balances(db) == BALANCES
+    assert count_rows(db, "payments") == 300
```

</details>

<details><summary>Tool result</summary>

```
      60 tests/conftest.py
      41 tests/test_migrations.py
      96 tests/payments/test_concurrency.py
      26 tests/payments/conftest.py
      62 tests/payments/test_service.py
      32 tests/payments/database.py
     121 tests/payments/test_schema.py
      76 tests/payments/test_commands.py
      27 tests/payments/sample.py
      72 tests/payments/test_domain.py
      47 tests/payments/fakes.py
     201 tests/payments/test_api.py
      41 tests/payments/test_money.py
      96 tests/shared/test_error_handlers.py
      87 tests/shared/test_db.py
      36 tests/shared/test_settings.py
    1121 total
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

from tax_dom.main import create_app
from tax_dom.shared.settings import Settings
from tests.payments.sample import BALANCES


@pytest.fixture
def db(engine: Engine) -> Engine:
    """The database with the three firms of the brief."""
    with engine.begin() as connection:
        connection.execute(
            text("INSERT INTO firms (name, balance_cents, uuid) VALUES (:uuid, :balance, :uuid)"),
            [{"uuid": uuid, "balance": balance} for uuid, balance in BALANCES.items()],
        )
    return engine


@pytest.fixture
def client(settings: Settings, db: Engine) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as client:
        yield client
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
> - [ ] API keys
> - [ ] Idempotency key
> - [ ] Docker Compose, demo data, health check, CI

## Approach

`POST /bulk-payments` does everything in one short database transaction:

1. Validate the body and convert the amounts to integer cents. No transaction is open yet.
2. Lock the payer and all payees with one `SELECT ... ORDER BY id FOR UPDATE`.
3. Apply the rules to the locked rows: no payment to itself, all firms exist, the balance covers
   the total. If any rule fails, roll back and answer 422.
4. Change the balances, store the payments, commit, and only then answer 201.

The locks live in the database, so this holds for any number of server instances. Two requests
cannot spend the same money, because the second one waits and then reads the new balance. They do
not deadlock either, because every request locks firms in the same order. The price is that
simultaneous payments to one popular firm wait for each other.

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
```

</details>

### Tool call: Bash · Print test helpers, API tests and wiring code · 20:33:24

```shell
cat tests/payments/database.py tests/payments/sample.py tests/payments/test_api.py tests/payments/test_service.py src/tax_dom/payments/api.py src/tax_dom/payments/dependencies.py src/tax_dom/shared/dependencies.py src/tax_dom/shared/error_handlers.py; cat src/tax_dom/payments/infra/orm.py
```

### Tool call: Bash · Run linters, type checkers and the test suite · 20:33:25

```shell
uv run ruff check .; uv run ruff format --check .; uv run pyright | tail -3; uv run mypy | tail -3; uv run pytest -q --durations=6 2>&1 | tail -25
```

<details><summary>Tool result</summary>

```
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

PINECREST = "3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41"
LOPEZ = "8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10"
NAIR = "e5f18b3c-2a9d-4c07-8e6b-1d4a7f9c3b25"
UNKNOWN = "00000000-0000-4000-8000-000000000000"

BALANCES = {PINECREST: 5_000_000, LOPEZ: 50_000, NAIR: 200_000}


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
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from tax_dom.main import create_app
from tax_dom.shared.settings import Settings
from tests.payments.database import count_rows, read_balances, wait_for_blocked_queries
from tests.payments.sample import (
    BALANCES,
    LOPEZ,
    NAIR,
    PINECREST,
    SAMPLE_REQUEST,
    UNKNOWN,
    bulk_payment,
    payment,
)


def test_sample_request_moves_money_and_stores_payments(client: TestClient, db: Engine) -> None:
    response = client.post("/bulk-payments", json=SAMPLE_REQUEST)

    assert response.status_code == 201
    assert read_balances(db) == {PINECREST: 3_674_875, LOPEZ: 170_075, NAIR: 1_405_050}
    with db.connect() as connection:
        stored = connection.execute(
            text(
                "SELECT payer.uuid AS payer, payee.uuid AS payee, amount_cents, description "
                "FROM payments "
                "JOIN firms payer ON payer.id = payer_firm_id "
                "JOIN firms payee ON payee.id = payee_firm_id ORDER BY position"
            )
        ).all()
    assert [tuple(row) for row in stored] == [
        (PINECREST, NAIR, 625_000, "Overflow returns, August 2026"),
        (PINECREST, NAIR, 580_050, "Amended returns, August 2026"),
        (PINECREST, LOPEZ, 120_075, "Bookkeeping cleanup, 3 clients"),
    ]


def test_response_describes_created_payments_in_request_order(
    client: TestClient, db: Engine
) -> None:
    body = client.post("/bulk-payments", json=SAMPLE_REQUEST).json()

    with db.connect() as connection:
        ids = connection.execute(text("SELECT id FROM payments ORDER BY position")).scalars().all()
        bulk_payment_id = connection.execute(text("SELECT id FROM bulk_payments")).scalar_one()
    assert body.pop("created_at")
    assert body == {
        "id": bulk_payment_id,
        "payer_firm_uuid": PINECREST,
        "total_amount": "13251.25",
        "payments": [
            {"id": ids[0], **SAMPLE_REQUEST["payments"][0], "amount": "6250.00"},
            {"id": ids[1], **SAMPLE_REQUEST["payments"][1], "amount": "5800.50"},
            {"id": ids[2], **SAMPLE_REQUEST["payments"][2], "amount": "1200.75"},
        ],
    }


def test_largest_request_is_applied(client: TestClient, db: Engine) -> None:
    request = bulk_payment(PINECREST, *[payment(NAIR, "0.01", str(i)) for i in range(1000)])

    response = client.post("/bulk-payments", json=request)

    assert response.status_code == 201
    assert [p["description"] for p in response.json()["payments"]] == [str(i) for i in range(1000)]
    assert read_balances(db)[NAIR] == BALANCES[NAIR] + 1000


def test_request_for_the_whole_balance_is_applied(client: TestClient, db: Engine) -> None:
    request = bulk_payment(LOPEZ, payment(NAIR, "200"), payment(PINECREST, "300"))

    response = client.post("/bulk-payments", json=request)

    assert response.status_code == 201
    assert read_balances(db)[LOPEZ] == 0


@pytest.mark.parametrize(
    ("request_body", "error_code"),
    [
        pytest.param(
            bulk_payment(LOPEZ, payment(NAIR, "500"), payment(PINECREST, "0.01")),
            "insufficient_funds",
            id="one-cent-short",
        ),
        pytest.param(
            bulk_payment(PINECREST, payment(NAIR, "1"), payment(UNKNOWN, "1")),
            "unknown_firm",
            id="unknown-payee",
        ),
        pytest.param(
            bulk_payment(PINECREST, payment(NAIR, "1"), payment(PINECREST, "1")),
            "self_payment",
            id="self-payment",
        ),
        pytest.param(
            bulk_payment(PINECREST, payment(NAIR, "1"), payment(LOPEZ, "-1")),
            "invalid_request",
            id="malformed",
        ),
    ],
)
def test_denied_request_changes_nothing(
    client: TestClient, db: Engine, request_body: dict[str, Any], error_code: str
) -> None:
    response = client.post("/bulk-payments", json=request_body)

    assert response.status_code == 422
    assert response.json()["error_code"] == error_code
    assert read_balances(db) == BALANCES
    assert count_rows(db, "payments") == 0
    assert count_rows(db, "bulk_payments") == 0


def test_failure_after_first_write_rolls_everything_back(settings: Settings, db: Engine) -> None:
    # The insert into payments comes last, after the balances have been changed.
    with db.begin() as connection:
        connection.execute(
            text("ALTER TABLE payments ADD CONSTRAINT test_failure CHECK (amount_cents <> 120075)")
        )
    try:
        with TestClient(create_app(settings), raise_server_exceptions=False) as client:
            response = client.post("/bulk-payments", json=SAMPLE_REQUEST)
    finally:
        with db.begin() as connection:
            connection.execute(text("ALTER TABLE payments DROP CONSTRAINT test_failure"))

    assert response.status_code == 500
    assert read_balances(db) == BALANCES
    assert count_rows(db, "payments") == 0
    assert count_rows(db, "bulk_payments") == 0


def test_created_at_is_the_time_of_the_transfer_not_of_the_wait(
    client: TestClient, db: Engine
) -> None:
    with ThreadPoolExecutor(1) as executor:
        with db.begin() as other_transaction:
            other_transaction.execute(text("SELECT id FROM firms FOR UPDATE"))
            future = executor.submit(client.post, "/bulk-payments", json=SAMPLE_REQUEST)
            wait_for_blocked_queries(db, 1)
            released_at = other_transaction.execute(text("SELECT clock_timestamp()")).scalar_one()
        response = future.result()

    assert datetime.fromisoformat(response.json()["created_at"]) > released_at


def test_locked_firm_returns_503_and_changes_nothing(
    database_url: str, db: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    settings = Settings.model_validate({"database_url": database_url, "db_lock_timeout_ms": 100})

    with TestClient(create_app(settings)) as client, db.begin() as other_transaction:
        other_transaction.execute(
            text("SELECT id FROM firms WHERE uuid = :uuid FOR UPDATE"), {"uuid": LOPEZ}
        )
        with caplog.at_level(logging.INFO, logger="tax_dom"):
            response = client.post("/bulk-payments", json=SAMPLE_REQUEST)

    assert response.status_code == 503
    assert response.json()["error_code"] == "database_busy"
    assert read_balances(db) == BALANCES
    # The statement lists every firm of the request: it must not flood the log.
    assert "LockNotAvailable" in caplog.text
    assert "SELECT" not in caplog.text


def test_unreachable_database_returns_503_with_unknown_outcome() -> None:
    settings = Settings.model_validate(
        {"database_url": "postgresql+psycopg://user:s3cret@127.0.0.1:1/app"}
    )

    with TestClient(create_app(settings)) as client:
        response = client.post("/bulk-payments", json=SAMPLE_REQUEST)

    assert response.status_code == 503
    assert response.json()["error_code"] == "database_unavailable"


def test_more_requests_than_connections_do_not_stall_the_pool(
    database_url: str, db: Engine
) -> None:
    settings = Settings.model_validate(
        {"database_url": database_url, "db_pool_size": 2, "db_pool_timeout_seconds": 2}
    )
    request = bulk_payment(PINECREST, payment(NAIR, "1"))

    with TestClient(create_app(settings)) as client, ThreadPoolExecutor(20) as executor:
        futures = [executor.submit(client.post, "/bulk-payments", json=request) for _ in range(60)]
        responses = [future.result() for future in futures]

    assert {response.status_code for response in responses} == {201}
    assert read_balances(db)[PINECREST] == BALANCES[PINECREST] - 60 * 100
import logging
from collections.abc import Collection
from uuid import UUID

import pytest

from tax_dom.payments.commands import CreateBulkPaymentCommand
from tax_dom.payments.domain import Firm
from tax_dom.payments.service import BulkPaymentsService
from tax_dom.shared.exceptions import RequestDeniedError
from tests.payments.fakes import FakePaymentsRepository, FakeTransactionManager
from tests.payments.sample import LOPEZ, NAIR, bulk_payment, payment

FIRMS = (Firm(1, UUID(LOPEZ), 50_000), Firm(2, UUID(NAIR), 0))


def test_accepted_request_is_committed_and_logged_without_descriptions(
    caplog: pytest.LogCaptureFixture,
) -> None:
    transactions = FakeTransactionManager()
    repository = FakePaymentsRepository(FIRMS, transactions)
    command = CreateBulkPaymentCommand.model_validate(
        bulk_payment(LOPEZ, payment(NAIR, "500", "client John Doe"))
    )

    with caplog.at_level(logging.INFO):
        result = BulkPaymentsService(repository, transactions).create(command)

    assert result.total_amount == "500.00"
    assert transactions.outcome == "committed"
    assert caplog.messages == [f"bulk payment applied id=1 payer={LOPEZ} payments=1 total=500.00"]


def test_denied_request_is_rolled_back_and_logged(caplog: pytest.LogCaptureFixture) -> None:
    transactions = FakeTransactionManager()
    repository = FakePaymentsRepository(FIRMS, transactions)
    command = CreateBulkPaymentCommand.model_validate(bulk_payment(LOPEZ, payment(NAIR, "500.01")))

    with caplog.at_level(logging.INFO), pytest.raises(RequestDeniedError):
        BulkPaymentsService(repository, transactions).create(command)

    assert repository.applied == []
    assert transactions.outcome == "rolled back"
    assert caplog.messages == [
        f"bulk payment denied error_code=insufficient_funds payer={LOPEZ} payments=1 total=500.01"
    ]


def test_unexpected_failure_is_logged_with_payer_and_total(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class BrokenRepository(FakePaymentsRepository):
        def lock_firms(self, uuids: Collection[UUID]) -> list[Firm]:
            raise ConnectionError

    transactions = FakeTransactionManager()
    command = CreateBulkPaymentCommand.model_validate(bulk_payment(LOPEZ, payment(NAIR, "500")))

    with caplog.at_level(logging.INFO), pytest.raises(ConnectionError):
        BulkPaymentsService(BrokenRepository(FIRMS, transactions), transactions).create(command)

    assert caplog.messages == [f"bulk payment failed payer={LOPEZ} payments=1 total=500.00"]
from http import HTTPStatus

from fastapi import APIRouter

from tax_dom.payments.commands import CreateBulkPaymentCommand
from tax_dom.payments.dependencies import BulkPaymentsServiceDep
from tax_dom.payments.dto import BulkPaymentDTO
from tax_dom.shared.error_handlers import ErrorDTO

router = APIRouter(tags=["payments"])


@router.post(
    "/bulk-payments",
    summary="Pay many firms at once",
    status_code=HTTPStatus.CREATED,
    responses={
        HTTPStatus.UNPROCESSABLE_ENTITY: {
            "model": ErrorDTO,
            "description": "Denied: nothing was applied.",
        },
        HTTPStatus.SERVICE_UNAVAILABLE: {
            "model": ErrorDTO,
            "description": "The database is busy or unavailable.",
        },
    },
)
def create_bulk_payment(
    command: CreateBulkPaymentCommand, service: BulkPaymentsServiceDep
) -> BulkPaymentDTO:
    """Apply all payments of the request, or none of them.

    On **201** the money has already moved: the payer is debited and every payee is credited.

    On **422** nothing has changed; `error_code` tells why:
    - `invalid_request`: the body is malformed;
    - `self_payment`: the payer is also a payee;
    - `unknown_firm`: `details.firm_uuids` lists the firms that do not exist;
    - `insufficient_funds`: the balance is below `details.required_amount`.

    On **503** with `database_busy` nothing was applied and the request can be repeated; with
    `database_unavailable` the outcome is unknown.
    """
    return service.create(command)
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

from tax_dom.shared.exceptions import RequestDeniedError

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


def _handle_request_denied(_: Request, exc: RequestDeniedError) -> JSONResponse:
    return _error_response(
        HTTPStatus.UNPROCESSABLE_ENTITY,
        error_code=exc.error_code,
        message=exc.message,
        details=exc.details,
    )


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
        message="The database is unavailable. It is unknown whether the request was applied.",
    )


def _handle_unexpected_error(_: Request, __: Exception) -> JSONResponse:
    # Starlette re-raises the exception after responding, so the server logs the traceback.
    return _error_response(
        HTTPStatus.INTERNAL_SERVER_ERROR,
        error_code="internal_error",
        message="Unexpected server error.",
    )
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
```

</details>

<details><summary>Tool result</summary>

```
All checks passed!
46 files already formatted
0 errors, 0 warnings, 0 informations
Success: no issues found in 44 source files
........................................................................ [ 63%]
..........................................                               [100%]
============================= slowest 6 durations ==============================
1.40s setup    tests/payments/test_api.py::test_sample_request_moves_money_and_stores_payments
0.52s call     tests/payments/test_concurrency.py::test_firms_paying_each_other_do_not_deadlock
0.32s call     tests/shared/test_db.py::test_idle_transaction_timeout_returns_503
0.22s call     tests/payments/test_api.py::test_more_requests_than_connections_do_not_stall_the_pool
0.14s call     tests/payments/test_api.py::test_locked_firm_returns_503_and_changes_nothing
0.14s teardown tests/test_migrations.py::test_migrations_can_be_reverted_and_reapplied
114 passed in 4.51s
```

</details>

### Tool call: Bash · Run mutation checks and repeated runs in a scratch copy · 20:33:44

```shell
S=/private/tmp/claude-501/s/047520569103/scratchpad; mkdir -p $S/mut && git archive HEAD | tar -x -C $S/mut && cd $S/mut && unset VIRTUAL_ENV && uv sync -q 2>&1 | tail -3
uv run python -c "import tax_dom; print(tax_dom.__file__)"
R=src/tax_dom/payments/infra/repository.py; cp $R $S/repo.orig; D=src/tax_dom/payments/domain.py; cp $D $S/domain.orig
t(){ echo "=== $1"; diff -q $R $S/repo.orig >/dev/null && diff -q $D $S/domain.orig >/dev/null && echo "(no mutation applied)"; uv run pytest -q tests/payments/test_concurrency.py tests/payments/test_api.py 2>&1 | grep -E '^(FAILED|ERROR)|passed|failed' | cut -c1-230; cp $S/repo.orig $R; cp $S/domain.orig $D; }
t baseline
sed -i '' '/\.with_for_update()/d' $R; t "no FOR UPDATE"
sed -i '' '/\.order_by(FirmRow.id)/d' $R; t "no ORDER BY"
sed -i '' 's/order_by(FirmRow.id)/order_by(FirmRow.uuid)/' $R; t "ORDER BY uuid"
sed -i '' 's/order_by(FirmRow.id)/order_by(FirmRow.id.desc())/' $R; t "ORDER BY id DESC"
sed -i '' 's/with_for_update()/with_for_update(read=True)/' $R; t "FOR SHARE"
sed -i '' 's/with_for_update()/with_for_update(skip_locked=True)/' $R; t "SKIP LOCKED"
sed -i '' 's/payer.balance_cents < total_cents/payer.balance_cents <= total_cents/' $D; t "<= balance"
python3 - $R <<'E'
import sys;p=sys.argv[1];s=open(p).read()
s=s.replace("        rows = self._session.execute(\n            select(FirmRow.id,","        stale = {r.id: r.balance_cents for r in self._session.execute(select(FirmRow.id, FirmRow.balance_cents))}\n        rows = self._session.execute(\n            select(FirmRow.id,",1).replace("balance_cents=row.balance_cents)","balance_cents=stale[row.id])")
open(p,"w").write(s)
E
t "balance read before lock"
echo "=== repeat x25"; for i in $(seq 25); do uv run pytest -q tests/payments/test_concurrency.py 2>&1 | grep -E '^FAILED|passed|failed'; done | sed 's/ in .*//' | sort | uniq -c
```

<details><summary>Tool result</summary>

```
/private/tmp/claude-501/s/047520569103/scratchpad/mut/src/tax_dom/__init__.py
=== baseline
(no mutation applied)
16 passed in 3.23s
=== no FOR UPDATE
FAILED tests/payments/test_concurrency.py::test_simultaneous_requests_cannot_spend_the_same_money
FAILED tests/payments/test_concurrency.py::test_firms_are_locked_in_id_order_whoever_pays
FAILED tests/payments/test_concurrency.py::test_firms_paying_each_other_do_not_deadlock
3 failed, 13 passed in 23.14s
=== no ORDER BY
FAILED tests/payments/test_concurrency.py::test_firms_are_locked_in_id_order_whoever_pays
FAILED tests/payments/test_concurrency.py::test_firms_paying_each_other_do_not_deadlock
2 failed, 14 passed in 13.50s
=== ORDER BY uuid
FAILED tests/payments/test_concurrency.py::test_firms_are_locked_in_id_order_whoever_pays
1 failed, 15 passed in 3.31s
=== ORDER BY id DESC
FAILED tests/payments/test_concurrency.py::test_firms_are_locked_in_id_order_whoever_pays
1 failed, 15 passed in 3.25s
=== FOR SHARE
FAILED tests/payments/test_concurrency.py::test_simultaneous_requests_cannot_spend_the_same_money
FAILED tests/payments/test_concurrency.py::test_firms_paying_each_other_do_not_deadlock
FAILED tests/payments/test_api.py::test_more_requests_than_connections_do_not_stall_the_pool
3 failed, 13 passed in 34.27s
=== SKIP LOCKED
FAILED tests/payments/test_concurrency.py::test_simultaneous_requests_cannot_spend_the_same_money
FAILED tests/payments/test_concurrency.py::test_firms_are_locked_in_id_order_whoever_pays
FAILED tests/payments/test_concurrency.py::test_firms_paying_each_other_do_not_deadlock
FAILED tests/payments/test_api.py::test_created_at_is_the_time_of_the_transfer_not_of_the_wait
FAILED tests/payments/test_api.py::test_locked_firm_returns_503_and_changes_nothing
FAILED tests/payments/test_api.py::test_more_requests_than_connections_do_not_stall_the_pool
6 failed, 10 passed in 17.86s
=== <= balance
FAILED tests/payments/test_concurrency.py::test_simultaneous_requests_cannot_spend_the_same_money
FAILED tests/payments/test_api.py::test_request_for_the_whole_balance_is_applied
2 failed, 14 passed in 3.24s
=== balance read before lock
FAILED tests/payments/test_concurrency.py::test_simultaneous_requests_cannot_spend_the_same_money
1 failed, 15 passed in 3.50s
=== repeat x25
  25 3 passed
Shell cwd was reset to /Users/nikitarozkov/PycharmProjects/tax_dom
```

</details>

### Tool call: Bash · Measure failures with conditional updates and with unordered locks in parallel · 20:37:08

```shell
S=/private/tmp/claude-501/s/047520569103/scratchpad; unset VIRTUAL_ENV
for v in cond noorder; do mkdir -p $S/$v; git archive HEAD | tar -x -C $S/$v; done
python3 - $S <<'E'
import sys
S=sys.argv[1]; R="/src/tax_dom/payments/infra/repository.py"; T="/tests/payments/test_concurrency.py"
def sub(p,*prs):
    s=open(p).read()
    for a,b in prs:
        assert a in s,a; s=s.replace(a,b,1)
    open(p,"w").write(s)
sub(S+"/noorder"+R,("            .order_by(FirmRow.id)\n",""))
sub(S+"/cond"+R,("            .order_by(FirmRow.id)\n            .with_for_update()\n",""),
 ("        changes = [(settlement.payer.id, -settlement.total_cents)] + [","""        debited = self._session.execute(
            update(FirmRow)
            .where(FirmRow.id == settlement.payer.id, FirmRow.balance_cents >= settlement.total_cents)
            .values(balance_cents=FirmRow.balance_cents - settlement.total_cents)
            .returning(FirmRow.id)
        ).all()
        assert debited
        changes = ["""))
for v in("cond","noorder"):
    sub(S+"/"+v+T,("    assert Counter(response.status_code for response in responses) == {201: 150}",
    "    print('RESULT', Counter(response.status_code for response in responses))\n    return"))
E
run(){ cd $S/$1 && uv sync -q && for i in 1 2 3; do uv run pytest -q -s --log-cli-level=WARNING tests/payments/test_concurrency.py -k paying_each_other > $S/$1.$i.log 2>&1; done; }
run cond & run noorder & wait
for v in cond noorder; do for i in 1 2 3; do echo "== $v $i"; f=$S/$v.$i.log; grep -o 'RESULT.*' $f; grep -oE 'database failure: [A-Za-z]+' $f | sort | uniq -c; tail -1 $f; done; done
```

### Tool call: Bash · Check repo cleanliness, commit messages and containers · 20:37:09

```shell
git status --short; git log --format='%h %an%n%B' main..HEAD; docker ps --format '{{.Names}} {{.Image}} {{.Status}}'
```

<details><summary>Tool result</summary>

```
== cond 1
RESULT Counter({<HTTPStatus.SERVICE_UNAVAILABLE: 503>: 145, 201: 5})
  59 database failure: DeadlockDetected
  86 database failure: LockNotAvailable
======================= 1 passed, 2 deselected in 23.66s =======================
== cond 2
RESULT Counter({<HTTPStatus.SERVICE_UNAVAILABLE: 503>: 148, 201: 2})
  68 database failure: DeadlockDetected
  80 database failure: LockNotAvailable
======================= 1 passed, 2 deselected in 20.67s =======================
== cond 3
RESULT Counter({<HTTPStatus.SERVICE_UNAVAILABLE: 503>: 147, 201: 3})
  70 database failure: DeadlockDetected
  75 database failure: LockNotAvailable
   2 database failure: QueryCanceled
======================= 1 passed, 2 deselected in 23.72s =======================
== noorder 1
RESULT Counter({201: 94, <HTTPStatus.SERVICE_UNAVAILABLE: 503>: 56})
   7 database failure: DeadlockDetected
  49 database failure: LockNotAvailable
======================= 1 passed, 2 deselected in 10.17s =======================
== noorder 2
RESULT Counter({201: 114, <HTTPStatus.SERVICE_UNAVAILABLE: 503>: 36})
   9 database failure: DeadlockDetected
  27 database failure: LockNotAvailable
======================= 1 passed, 2 deselected in 9.18s ========================
== noorder 3
RESULT Counter({201: 96, <HTTPStatus.SERVICE_UNAVAILABLE: 503>: 54})
   6 database failure: DeadlockDetected
  48 database failure: LockNotAvailable
======================= 1 passed, 2 deselected in 9.14s ========================
```

</details>

<details><summary>Tool result</summary>

```
4b34630 ronikita9807
docs: record the concurrency findings

Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>

62da160 ronikita9807
test: cover races between two instances and spending the whole balance

Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>

[redacted]-postgres-1 postgres:17-alpine Up 2 weeks (healthy)
```

</details>

## Claude · 20:38:41

**Ветку можно сливать: блокирующих замечаний нет.** Код в `src/` она не меняет, только тесты и документацию. Репозиторий я не трогал, поломки проверял в отдельных копиях.

## Проверки
- `ruff check`, `ruff format --check`, `pyright` и `mypy` без ошибок, `pytest`: 114 passed.
- `test_concurrency.py` прошёл 25 раз подряд без сбоев.

**Намеренные поломки кода.** Каждую поймал хотя бы один новый тест:

| Поломка | `cannot_spend_the_same_money` | `locked_in_id_order` | `do_not_deadlock` |
|---|---|---|---|
| без `FOR UPDATE` | упал | упал | упал |
| без `ORDER BY` | – | упал | упал |
| `ORDER BY uuid` или `id DESC` | – | упал | – |
| `FOR SHARE` вместо `FOR UPDATE` | упал | – | упал |
| `SKIP LOCKED` | упал | упал | упал |
| баланс прочитан до блокировки | упал | – | – |
| `<=` вместо `<` в проверке баланса | упал | – | – |

- `<=` ловит и новый тест на списание всего баланса в `test_api.py`.
- Тест порядка блокировок не дублирует тест на дедлоки: только он замечает сортировку не по тому полю.

**Утверждение в README подтвердилось.** С условным `UPDATE` за три прогона упало 145, 148 и 147 запросов из 150, почти все из-за дедлоков и `lock_timeout`.

**Обязательные сценарии этапа закрыты:** два экземпляра с отдельными пулами, параллельные списания одного плательщика, встречные платежи, «средств ровно хватает».

## Необязательное замечание
**`tests/payments/test_concurrency.py:28-38`: тест зависит от настроек по умолчанию.**
- **Размер пула.** 20 одновременно заблокированных запросов получаются только потому, что `db_pool_size = 10` и экземпляров два. Если уменьшить пул, тест упадёт с невнятным `expected 20 blocked queries`.
- **`lock_timeout`.** Все 20 запросов должны встать в очередь раньше, чем у первого истекут 2 секунды. Локально запас большой, но на медленном раннере GitHub Actions (этап 9) часть запросов может получить 503.

Я бы задал в фикстуре `instances` явные `db_pool_size=10` и, например, `db_lock_timeout_ms=10_000`, а `db_statement_timeout_ms` поднял бы выше этого значения. Тест на дедлоки при этом останется рабочим: дедлок Postgres находит сам примерно через секунду, и запрос всё равно получит 503.

Это можно сделать сейчас отдельным коммитом или на этапе 9 вместе с CI. При слиянии не забудьте сменить статус этапа 6 в `CLAUDE.md` на «готово».
