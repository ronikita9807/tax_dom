# Review session `0e4be573-2024-41be-9ff9-c82df2bc3d2f`

Times are in UTC.

## User · 20:41:44

<command-name>/clear</command-name>
            <command-message>clear</command-message>
            <command-args></command-args>

## User · 20:46:04



<pasted_content id="8c22">
На что посмотреть в ревью

1. Разделение ролей: зависимость в src/tax_dom/auth/dependencies.py отвечает «кто это», а сервис в src/tax_dom/payments/service.py решает «можно ли ему».
2. Проверка ключа завершает свою транзакцию до основного хендлера, иначе под нагрузкой пул мог бы встать.
3. Битый JSON без ключа даёт 422, а не 401. FastAPI разбирает JSON раньше, чем проверяет ключ. Данные при этом не раскрываются, поэтому оставил так. Ошибки в полях без ключа дают 401.
4. auth читает таблицу firms из модуля payments напрямую, чтобы одним запросом получить UUID фирмы. Это небольшое отступление от границ модулей ради простоты.

Запускать пример из PDF теперь нужно с ключом. Демо-ключи и готовый curl появятся на этапе 9, вместе с Docker Compose.

Запрос для соседней сессии:

Проведи ревью ветки feat/api-key-auth относительно main по правилам из CLAUDE.md.
</pasted_content id="8c22">


### Tool call: Bash · Show the branch diff against main · 20:46:05

```shell
git status --short; git diff main...HEAD --stat; git diff main...HEAD
```

### Tool call: Bash · Read the full auth, service and shared code · 20:46:06

```shell
cat src/tax_dom/auth/*.py src/tax_dom/payments/{api,service,dependencies,ports}.py src/tax_dom/shared/*.py src/tax_dom/main.py
```

### Tool call: Bash · Run linters, type checkers and tests · 20:46:07

```shell
uv run ruff check .; uv run ruff format --check .; uv run pyright; uv run mypy; uv run pytest -q 2>&1 | tail -30
```

<details><summary>Tool result</summary>

```
 CLAUDE.md                            |  8 ++++--
 README.md                            |  5 ++--
 src/tax_dom/auth/api_keys.py         | 22 ++++++++++++++++
 src/tax_dom/auth/dependencies.py     | 34 ++++++++++++++++++++++++
 src/tax_dom/payments/api.py          | 17 ++++++++++--
 src/tax_dom/payments/service.py      | 21 ++++++++++++---
 src/tax_dom/shared/error_handlers.py | 29 ++++++++++++++++++---
 src/tax_dom/shared/exceptions.py     |  8 ++++++
 tests/payments/conftest.py           | 12 +++++++--
 tests/payments/sample.py             | 10 ++++++++
 tests/payments/test_api.py           | 50 ++++++++++++++++++++++++++++--------
 tests/payments/test_concurrency.py   | 16 +++++-------
 tests/payments/test_service.py       | 29 ++++++++++++++++++---
 13 files changed, 223 insertions(+), 38 deletions(-)
diff --git a/CLAUDE.md b/CLAUDE.md
index 4ce488b..02ed5a0 100644
--- a/CLAUDE.md
+++ b/CLAUDE.md
@@ -64,6 +64,8 @@ Python 3.14, `uv`, src-layout (`src/tax_dom/`). Модульная гексаг
 - Таблица `api_keys`: FK на фирму, `UNIQUE` на хеш. Храним **только SHA-256** ключа: ключ
   случайный и длинный, поэтому медленный хеш не нужен. Ключи не логируем.
 - Реализация — одна зависимость и небольшой файл запроса, **без** портов и сервиса.
+  Зависимость отвечает «кто это» (401), сервис — «можно ли ему» (403, до блокировок).
+- 401 приходит раньше проверки полей тела: посторонний не узнаёт ничего о формате.
 - Сид создаёт демо-ключи трёх фирм. Они указаны в README вместе с готовым `curl`, чтобы
   проверяющий мог сразу отправить пример.
 
@@ -179,8 +181,8 @@ SQLAlchemy: вторая повторяет весь SQL.
 | 3 | Схема БД и миграция | `feat/database-schema` | готово |
 | 4 | Разбор запроса и правила `settle()` | `feat/payment-domain-rules` | готово |
 | 5 | `POST /bulk-payments`: блокировки, транзакция, 201/422/503, лог исхода | `feat/bulk-payment-endpoint` | готово |
-| 6 | Тесты конкуренции | `test/concurrency` | на ревью |
-| 7 | API-ключ | — | |
+| 6 | Тесты конкуренции | `test/concurrency` | готово |
+| 7 | API-ключ | `feat/api-key-auth` | на ревью |
 | 8 | Идемпотентность | — | |
 | 9 | `/health`, Docker Compose, сид, GitHub Actions | — | |
 | 10 | README: решение, запуск, проверка | `main` | |
@@ -335,6 +337,8 @@ src/tax_dom/
       repository.py         # PostgreSQL* implementation, locking
   auth/                     # API key -> firm
     orm.py                  # ApiKeyRow
+    api_keys.py             # hashing and lookup
+    dependencies.py         # X-API-Key -> uuid of the calling firm
   shared/
     exceptions.py           # domain exception hierarchy
     error_handlers.py       # exception -> HTTP mapping, the single error body
diff --git a/README.md b/README.md
index d2f4cb4..7ed33f0 100644
--- a/README.md
+++ b/README.md
@@ -11,7 +11,7 @@ payment is applied, or none is.
 > - [x] Request validation and the rules that accept or deny a request
 > - [x] `POST /bulk-payments`: row locks and a single transaction
 > - [x] Concurrency tests
-> - [ ] API keys
+> - [x] API keys
 > - [ ] Idempotency key
 > - [ ] Docker Compose, demo data, health check, CI
 
@@ -48,7 +48,8 @@ the rules can be tested without a database and the locking code can be reviewed
 - All balances live in our own database, so one database transaction is enough: there are no
   external payment providers to coordinate with.
 - The brief does not mention access control. Moving money for anyone who knows a firm's UUID
-  felt wrong, so each firm has its own API key and can only pay from its own balance.
+  felt wrong, so each firm has its own API key (`X-API-Key` header) and can only pay from its own
+  balance. A missing or unknown key gives 401, a key of another firm gives 403.
 - The brief sets no limit on the number of payments. We accept up to 1000 per request, so that
   a single request cannot hold locks on many firms for long.
 - An amount has at most 12 digits before the decimal point, so the total of the largest request
diff --git a/src/tax_dom/auth/api_keys.py b/src/tax_dom/auth/api_keys.py
new file mode 100644
index 0000000..5486e58
--- /dev/null
+++ b/src/tax_dom/auth/api_keys.py
@@ -0,0 +1,22 @@
+from hashlib import sha256
+from uuid import UUID
+
+from sqlalchemy import select
+from sqlalchemy.orm import Session
+
+from tax_dom.auth.orm import ApiKeyRow
+from tax_dom.payments.infra.orm import FirmRow
+
+
+def hash_api_key(key: str) -> str:
+    """A fast hash is enough: keys are long and random, so they cannot be guessed offline."""
+    return sha256(key.encode()).hexdigest()
+
+
+def find_firm_by_api_key(session: Session, key: str) -> UUID | None:
+    firm_uuid = session.execute(
+        select(FirmRow.uuid)
+        .join(ApiKeyRow, ApiKeyRow.firm_id == FirmRow.id)
+        .where(ApiKeyRow.key_hash == hash_api_key(key))
+    ).scalar_one_or_none()
+    return None if firm_uuid is None else UUID(firm_uuid)
diff --git a/src/tax_dom/auth/dependencies.py b/src/tax_dom/auth/dependencies.py
new file mode 100644
index 0000000..4688608
--- /dev/null
+++ b/src/tax_dom/auth/dependencies.py
@@ -0,0 +1,34 @@
+from typing import Annotated
+from uuid import UUID
+
+from fastapi import Depends, Security
+from fastapi.security import APIKeyHeader
+
+from tax_dom.auth.api_keys import find_firm_by_api_key
+from tax_dom.shared.dependencies import SessionDep
+from tax_dom.shared.exceptions import AuthenticationError
+
+_api_key_header = APIKeyHeader(
+    name="X-API-Key", description="API key of the paying firm.", auto_error=False
+)
+
+
+def get_caller_firm_uuid(
+    session: SessionDep, api_key: Annotated[str | None, Security(_api_key_header)]
+) -> UUID:
+    """Return the firm that owns the API key of the request."""
+    firm_uuid = None
+    if api_key:
+        # The transaction ends here: the handler runs in another thread, and a connection kept
+        # in between could stall the pool.
+        with session.begin():
+            firm_uuid = find_firm_by_api_key(session, api_key)
+    if firm_uuid is None:
+        # One answer for both cases; the key itself is never logged or returned.
+        raise AuthenticationError(
+            error_code="invalid_api_key", message="The X-API-Key header is missing or unknown."
+        )
+    return firm_uuid
+
+
+type CallerFirmUuidDep = Annotated[UUID, Depends(get_caller_firm_uuid)]
diff --git a/src/tax_dom/payments/api.py b/src/tax_dom/payments/api.py
index db00d67..b2c9f0a 100644
--- a/src/tax_dom/payments/api.py
+++ b/src/tax_dom/payments/api.py
@@ -2,6 +2,7 @@ from http import HTTPStatus
 
 from fastapi import APIRouter
 
+from tax_dom.auth.dependencies import CallerFirmUuidDep
 from tax_dom.payments.commands import CreateBulkPaymentCommand
 from tax_dom.payments.dependencies import BulkPaymentsServiceDep
 from tax_dom.payments.dto import BulkPaymentDTO
@@ -15,6 +16,14 @@ router = APIRouter(tags=["payments"])
     summary="Pay many firms at once",
     status_code=HTTPStatus.CREATED,
     responses={
+        HTTPStatus.UNAUTHORIZED: {
+            "model": ErrorDTO,
+            "description": "The API key is missing or unknown.",
+        },
+        HTTPStatus.FORBIDDEN: {
+            "model": ErrorDTO,
+            "description": "The API key belongs to a firm other than the payer.",
+        },
         HTTPStatus.UNPROCESSABLE_ENTITY: {
             "model": ErrorDTO,
             "description": "Denied: nothing was applied.",
@@ -26,10 +35,14 @@ router = APIRouter(tags=["payments"])
     },
 )
 def create_bulk_payment(
-    command: CreateBulkPaymentCommand, service: BulkPaymentsServiceDep
+    command: CreateBulkPaymentCommand,
+    caller_firm_uuid: CallerFirmUuidDep,
+    service: BulkPaymentsServiceDep,
 ) -> BulkPaymentDTO:
     """Apply all payments of the request, or none of them.
 
+    The `X-API-Key` header must hold a key of the paying firm.
+
     On **201** the money has already moved: the payer is debited and every payee is credited.
 
     On **422** nothing has changed; `error_code` tells why:
@@ -41,4 +54,4 @@ def create_bulk_payment(
     On **503** with `database_busy` nothing was applied and the request can be repeated; with
     `database_unavailable` the outcome is unknown.
     """
-    return service.create(command)
+    return service.create(command, caller_firm_uuid=caller_firm_uuid)
diff --git a/src/tax_dom/payments/service.py b/src/tax_dom/payments/service.py
index 4b32c85..e0b5ba1 100644
--- a/src/tax_dom/payments/service.py
+++ b/src/tax_dom/payments/service.py
@@ -1,11 +1,12 @@
 import logging
+from uuid import UUID
 
 from tax_dom.payments.commands import CreateBulkPaymentCommand
 from tax_dom.payments.domain import settle
 from tax_dom.payments.dto import BulkPaymentDTO
 from tax_dom.payments.money import format_amount
 from tax_dom.payments.ports import PaymentsRepository, TransactionManager
-from tax_dom.shared.exceptions import RequestDeniedError
+from tax_dom.shared.exceptions import PermissionDeniedError, RequestDeniedError
 
 logger = logging.getLogger(__name__)
 
@@ -15,11 +16,22 @@ class BulkPaymentsService:
         self._repository = repository
         self._transactions = transactions
 
-    def create(self, command: CreateBulkPaymentCommand) -> BulkPaymentDTO:
-        """Apply all payments in one transaction or raise ``RequestDeniedError``."""
+    def create(
+        self, command: CreateBulkPaymentCommand, *, caller_firm_uuid: UUID
+    ) -> BulkPaymentDTO:
+        """Apply all payments in one transaction.
+
+        Raise ``PermissionDeniedError`` if the caller is not the payer and ``RequestDeniedError``
+        if the request breaks a payment rule.
+        """
         firm_uuids = {command.payer_firm_uuid, *(p.payee_firm_uuid for p in command.payments)}
         outcome = "failed"
         try:
+            if caller_firm_uuid != command.payer_firm_uuid:
+                raise PermissionDeniedError(
+                    error_code="payer_is_not_caller",
+                    message="A firm can only pay from its own balance.",
+                )
             with self._transactions.begin():
                 firms = self._repository.lock_firms(firm_uuids)
                 settlement = settle(command, firms)
@@ -29,6 +41,9 @@ class BulkPaymentsService:
         except RequestDeniedError as error:
             outcome = f"denied error_code={error.error_code}"
             raise
+        except PermissionDeniedError as error:
+            outcome = f"denied error_code={error.error_code} caller={caller_firm_uuid}"
+            raise
         finally:
             # Failures too: if the outcome is unknown, the log must tell whose payment it was.
             self._log_outcome(command, outcome)
diff --git a/src/tax_dom/shared/error_handlers.py b/src/tax_dom/shared/error_handlers.py
index eb173a9..0068ba1 100644
--- a/src/tax_dom/shared/error_handlers.py
+++ b/src/tax_dom/shared/error_handlers.py
@@ -12,7 +12,12 @@ from sqlalchemy.exc import DBAPIError, OperationalError
 from sqlalchemy.exc import TimeoutError as PoolTimeoutError
 from starlette.exceptions import HTTPException
 
-from tax_dom.shared.exceptions import RequestDeniedError
+from tax_dom.shared.exceptions import (
+    AppError,
+    AuthenticationError,
+    PermissionDeniedError,
+    RequestDeniedError,
+)
 
 logger = logging.getLogger(__name__)
 
@@ -37,6 +42,8 @@ class ErrorDTO(BaseModel):
 
 def register_error_handlers(app: FastAPI) -> None:
     app.exception_handler(RequestDeniedError)(_handle_request_denied)
+    app.exception_handler(AuthenticationError)(_handle_unauthenticated)
+    app.exception_handler(PermissionDeniedError)(_handle_permission_denied)
     app.exception_handler(RequestValidationError)(_handle_invalid_request)
     app.exception_handler(HTTPException)(_handle_http_exception)
     app.exception_handler(PoolTimeoutError)(_handle_database_failure)
@@ -56,15 +63,31 @@ def _error_response(
     return JSONResponse(jsonable_encoder(body), status_code=status, headers=headers)
 
 
-def _handle_request_denied(_: Request, exc: RequestDeniedError) -> JSONResponse:
+def _app_error_response(
+    status: int, exc: AppError, headers: Mapping[str, str] | None = None
+) -> JSONResponse:
     return _error_response(
-        HTTPStatus.UNPROCESSABLE_ENTITY,
+        status,
         error_code=exc.error_code,
         message=exc.message,
         details=exc.details,
+        headers=headers,
     )
 
 
+def _handle_request_denied(_: Request, exc: RequestDeniedError) -> JSONResponse:
+    return _app_error_response(HTTPStatus.UNPROCESSABLE_ENTITY, exc)
+
+
+def _handle_unauthenticated(_: Request, exc: AuthenticationError) -> JSONResponse:
+    # HTTP requires a challenge with every 401.
+    return _app_error_response(HTTPStatus.UNAUTHORIZED, exc, {"WWW-Authenticate": "APIKey"})
+
+
+def _handle_permission_denied(_: Request, exc: PermissionDeniedError) -> JSONResponse:
+    return _app_error_response(HTTPStatus.FORBIDDEN, exc)
+
+
 def _handle_invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
     # Only these fields: "input" would echo client data back and "ctx" may not be serializable.
     errors = [
diff --git a/src/tax_dom/shared/exceptions.py b/src/tax_dom/shared/exceptions.py
index 6e19e6a..33bd23a 100644
--- a/src/tax_dom/shared/exceptions.py
+++ b/src/tax_dom/shared/exceptions.py
@@ -15,3 +15,11 @@ class AppError(Exception):
 
 class RequestDeniedError(AppError):
     """The request is well-formed but cannot be fulfilled; nothing was applied."""
+
+
+class AuthenticationError(AppError):
+    """The caller did not prove who it is."""
+
+
+class PermissionDeniedError(AppError):
+    """The caller is known but may not do this."""
diff --git a/tests/payments/conftest.py b/tests/payments/conftest.py
index ba8e74e..1e75080 100644
--- a/tests/payments/conftest.py
+++ b/tests/payments/conftest.py
@@ -4,19 +4,27 @@ import pytest
 from fastapi.testclient import TestClient
 from sqlalchemy import Engine, text
 
+from tax_dom.auth.api_keys import hash_api_key
 from tax_dom.main import create_app
 from tax_dom.shared.settings import Settings
-from tests.payments.sample import BALANCES
+from tests.payments.sample import API_KEYS, BALANCES
 
 
 @pytest.fixture
 def db(engine: Engine) -> Engine:
-    """The database with the three firms of the brief."""
+    """The database with the three firms of the brief and their API keys."""
     with engine.begin() as connection:
         connection.execute(
             text("INSERT INTO firms (name, balance_cents, uuid) VALUES (:uuid, :balance, :uuid)"),
             [{"uuid": uuid, "balance": balance} for uuid, balance in BALANCES.items()],
         )
+        connection.execute(
+            text(
+                "INSERT INTO api_keys (firm_id, key_hash) SELECT id, :hash FROM firms "
+                "WHERE uuid = :uuid"
+            ),
+            [{"uuid": uuid, "hash": hash_api_key(key)} for uuid, key in API_KEYS.items()],
+        )
     return engine
 
 
diff --git a/tests/payments/sample.py b/tests/payments/sample.py
index 1724ddd..0c79ebe 100644
--- a/tests/payments/sample.py
+++ b/tests/payments/sample.py
@@ -2,12 +2,16 @@
 
 from typing import Any
 
+from fastapi.testclient import TestClient
+from httpx2 import Response
+
 PINECREST = "3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41"
 LOPEZ = "8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10"
 NAIR = "e5f18b3c-2a9d-4c07-8e6b-1d4a7f9c3b25"
 UNKNOWN = "00000000-0000-4000-8000-000000000000"
 
 BALANCES = {PINECREST: 5_000_000, LOPEZ: 50_000, NAIR: 200_000}
+API_KEYS = {uuid: f"test-key-of-{uuid}" for uuid in BALANCES}
 
 
 # Any: raw JSON bodies.
@@ -25,3 +29,9 @@ SAMPLE_REQUEST = bulk_payment(
     payment(NAIR, "5800.5", "Amended returns, August 2026"),
     payment(LOPEZ, "1200.75", "Bookkeeping cleanup, 3 clients"),
 )
+
+
+def pay(client: TestClient, request: dict[str, Any]) -> Response:
+    """Send the request with the API key of its payer."""
+    headers = {"X-API-Key": API_KEYS[request["payer_firm_uuid"]]}
+    return client.post("/bulk-payments", json=request, headers=headers)
diff --git a/tests/payments/test_api.py b/tests/payments/test_api.py
index d25a68b..37dae2e 100644
--- a/tests/payments/test_api.py
+++ b/tests/payments/test_api.py
@@ -11,6 +11,7 @@ from tax_dom.main import create_app
 from tax_dom.shared.settings import Settings
 from tests.payments.database import count_rows, read_balances, wait_for_blocked_queries
 from tests.payments.sample import (
+    API_KEYS,
     BALANCES,
     LOPEZ,
     NAIR,
@@ -18,12 +19,13 @@ from tests.payments.sample import (
     SAMPLE_REQUEST,
     UNKNOWN,
     bulk_payment,
+    pay,
     payment,
 )
 
 
 def test_sample_request_moves_money_and_stores_payments(client: TestClient, db: Engine) -> None:
-    response = client.post("/bulk-payments", json=SAMPLE_REQUEST)
+    response = pay(client, SAMPLE_REQUEST)
 
     assert response.status_code == 201
     assert read_balances(db) == {PINECREST: 3_674_875, LOPEZ: 170_075, NAIR: 1_405_050}
@@ -46,7 +48,7 @@ def test_sample_request_moves_money_and_stores_payments(client: TestClient, db:
 def test_response_describes_created_payments_in_request_order(
     client: TestClient, db: Engine
 ) -> None:
-    body = client.post("/bulk-payments", json=SAMPLE_REQUEST).json()
+    body = pay(client, SAMPLE_REQUEST).json()
 
     with db.connect() as connection:
         ids = connection.execute(text("SELECT id FROM payments ORDER BY position")).scalars().all()
@@ -67,7 +69,7 @@ def test_response_describes_created_payments_in_request_order(
 def test_largest_request_is_applied(client: TestClient, db: Engine) -> None:
     request = bulk_payment(PINECREST, *[payment(NAIR, "0.01", str(i)) for i in range(1000)])
 
-    response = client.post("/bulk-payments", json=request)
+    response = pay(client, request)
 
     assert response.status_code == 201
     assert [p["description"] for p in response.json()["payments"]] == [str(i) for i in range(1000)]
@@ -77,7 +79,7 @@ def test_largest_request_is_applied(client: TestClient, db: Engine) -> None:
 def test_request_for_the_whole_balance_is_applied(client: TestClient, db: Engine) -> None:
     request = bulk_payment(LOPEZ, payment(NAIR, "200"), payment(PINECREST, "300"))
 
-    response = client.post("/bulk-payments", json=request)
+    response = pay(client, request)
 
     assert response.status_code == 201
     assert read_balances(db)[LOPEZ] == 0
@@ -111,7 +113,7 @@ def test_request_for_the_whole_balance_is_applied(client: TestClient, db: Engine
 def test_denied_request_changes_nothing(
     client: TestClient, db: Engine, request_body: dict[str, Any], error_code: str
 ) -> None:
-    response = client.post("/bulk-payments", json=request_body)
+    response = pay(client, request_body)
 
     assert response.status_code == 422
     assert response.json()["error_code"] == error_code
@@ -128,7 +130,7 @@ def test_failure_after_first_write_rolls_everything_back(settings: Settings, db:
         )
     try:
         with TestClient(create_app(settings), raise_server_exceptions=False) as client:
-            response = client.post("/bulk-payments", json=SAMPLE_REQUEST)
+            response = pay(client, SAMPLE_REQUEST)
     finally:
         with db.begin() as connection:
             connection.execute(text("ALTER TABLE payments DROP CONSTRAINT test_failure"))
@@ -145,7 +147,7 @@ def test_created_at_is_the_time_of_the_transfer_not_of_the_wait(
     with ThreadPoolExecutor(1) as executor:
         with db.begin() as other_transaction:
             other_transaction.execute(text("SELECT id FROM firms FOR UPDATE"))
-            future = executor.submit(client.post, "/bulk-payments", json=SAMPLE_REQUEST)
+            future = executor.submit(pay, client, SAMPLE_REQUEST)
             wait_for_blocked_queries(db, 1)
             released_at = other_transaction.execute(text("SELECT clock_timestamp()")).scalar_one()
         response = future.result()
@@ -153,6 +155,34 @@ def test_created_at_is_the_time_of_the_transfer_not_of_the_wait(
     assert datetime.fromisoformat(response.json()["created_at"]) > released_at
 
 
+@pytest.mark.parametrize("headers", [{}, {"X-API-Key": ""}, {"X-API-Key": "unknown"}])
+def test_request_without_valid_api_key_returns_401(
+    client: TestClient, db: Engine, headers: dict[str, str]
+) -> None:
+    response = client.post("/bulk-payments", json=SAMPLE_REQUEST, headers=headers)
+
+    assert response.status_code == 401
+    assert response.json()["error_code"] == "invalid_api_key"
+    assert response.headers["www-authenticate"] == "APIKey"
+    assert read_balances(db) == BALANCES
+
+
+def test_stranger_learns_nothing_about_the_body(client: TestClient) -> None:
+    response = client.post("/bulk-payments", json={})
+
+    assert response.status_code == 401
+
+
+def test_api_key_of_another_firm_returns_403(client: TestClient, db: Engine) -> None:
+    response = client.post(
+        "/bulk-payments", json=SAMPLE_REQUEST, headers={"X-API-Key": API_KEYS[LOPEZ]}
+    )
+
+    assert response.status_code == 403
+    assert response.json()["error_code"] == "payer_is_not_caller"
+    assert read_balances(db) == BALANCES
+
+
 def test_locked_firm_returns_503_and_changes_nothing(
     database_url: str, db: Engine, caplog: pytest.LogCaptureFixture
 ) -> None:
@@ -163,7 +193,7 @@ def test_locked_firm_returns_503_and_changes_nothing(
             text("SELECT id FROM firms WHERE uuid = :uuid FOR UPDATE"), {"uuid": LOPEZ}
         )
         with caplog.at_level(logging.INFO, logger="tax_dom"):
-            response = client.post("/bulk-payments", json=SAMPLE_REQUEST)
+            response = pay(client, SAMPLE_REQUEST)
 
     assert response.status_code == 503
     assert response.json()["error_code"] == "database_busy"
@@ -179,7 +209,7 @@ def test_unreachable_database_returns_503_with_unknown_outcome() -> None:
     )
 
     with TestClient(create_app(settings)) as client:
-        response = client.post("/bulk-payments", json=SAMPLE_REQUEST)
+        response = pay(client, SAMPLE_REQUEST)
 
     assert response.status_code == 503
     assert response.json()["error_code"] == "database_unavailable"
@@ -194,7 +224,7 @@ def test_more_requests_than_connections_do_not_stall_the_pool(
     request = bulk_payment(PINECREST, payment(NAIR, "1"))
 
     with TestClient(create_app(settings)) as client, ThreadPoolExecutor(20) as executor:
-        futures = [executor.submit(client.post, "/bulk-payments", json=request) for _ in range(60)]
+        futures = [executor.submit(pay, client, request) for _ in range(60)]
         responses = [future.result() for future in futures]
 
     assert {response.status_code for response in responses} == {201}
diff --git a/tests/payments/test_concurrency.py b/tests/payments/test_concurrency.py
index b9b0ced..5f6e244 100644
--- a/tests/payments/test_concurrency.py
+++ b/tests/payments/test_concurrency.py
@@ -12,7 +12,7 @@ from sqlalchemy import Engine, text
 from tax_dom.main import create_app
 from tax_dom.shared.settings import Settings
 from tests.payments.database import count_rows, read_balances, wait_for_blocked_queries
-from tests.payments.sample import BALANCES, LOPEZ, NAIR, PINECREST, bulk_payment, payment
+from tests.payments.sample import BALANCES, LOPEZ, NAIR, PINECREST, bulk_payment, pay, payment
 
 
 @pytest.fixture
@@ -31,10 +31,7 @@ def test_simultaneous_requests_cannot_spend_the_same_money(
         # All requests are in flight before any of them can read the balance.
         with db.begin() as gate:
             gate.execute(text("SELECT id FROM firms FOR UPDATE"))
-            futures = [
-                executor.submit(instances[i % 2].post, "/bulk-payments", json=request)
-                for i in range(20)
-            ]
+            futures = [executor.submit(pay, instances[i % 2], request) for i in range(20)]
             wait_for_blocked_queries(db, 20)
         responses = [future.result() for future in futures]
 
@@ -53,6 +50,8 @@ def test_firms_are_locked_in_id_order_whoever_pays(client: TestClient, db: Engin
     with db.begin() as connection:
         # Nair gets the lowest id but stays last both by uuid and by position in the table, so
         # neither an index scan nor a table scan returns the firms in the order of ids.
+        # Its API key refers to the old id and is not needed here.
+        connection.execute(text("DELETE FROM api_keys WHERE firm_id = 3"))
         connection.execute(text("UPDATE firms SET id = 0 WHERE uuid = :uuid"), {"uuid": NAIR})
     request = bulk_payment(LOPEZ, payment(PINECREST, "1"), payment(NAIR, "1"))
 
@@ -61,7 +60,7 @@ def test_firms_are_locked_in_id_order_whoever_pays(client: TestClient, db: Engin
             other_transaction.execute(
                 text("SELECT id FROM firms WHERE uuid = :uuid FOR UPDATE"), {"uuid": PINECREST}
             )
-            future = executor.submit(client.post, "/bulk-payments", json=request)
+            future = executor.submit(pay, client, request)
             wait_for_blocked_queries(db, 1)
             # Ids are Nair < Pinecrest < Lopez: the request holds Nair and waits for Pinecrest.
             free = other_transaction.execute(
@@ -84,10 +83,7 @@ def test_firms_paying_each_other_do_not_deadlock(
     ]
 
     with ThreadPoolExecutor(20) as executor:
-        futures = [
-            executor.submit(instances[i % 2].post, "/bulk-payments", json=requests[i % 3])
-            for i in range(150)
-        ]
+        futures = [executor.submit(pay, instances[i % 2], requests[i % 3]) for i in range(150)]
         responses = [future.result() for future in futures]
 
     assert Counter(response.status_code for response in responses) == {201: 150}
diff --git a/tests/payments/test_service.py b/tests/payments/test_service.py
index 4c59e5f..9fd76d3 100644
--- a/tests/payments/test_service.py
+++ b/tests/payments/test_service.py
@@ -7,7 +7,7 @@ import pytest
 from tax_dom.payments.commands import CreateBulkPaymentCommand
 from tax_dom.payments.domain import Firm
 from tax_dom.payments.service import BulkPaymentsService
-from tax_dom.shared.exceptions import RequestDeniedError
+from tax_dom.shared.exceptions import PermissionDeniedError, RequestDeniedError
 from tests.payments.fakes import FakePaymentsRepository, FakeTransactionManager
 from tests.payments.sample import LOPEZ, NAIR, bulk_payment, payment
 
@@ -24,7 +24,9 @@ def test_accepted_request_is_committed_and_logged_without_descriptions(
     )
 
     with caplog.at_level(logging.INFO):
-        result = BulkPaymentsService(repository, transactions).create(command)
+        result = BulkPaymentsService(repository, transactions).create(
+            command, caller_firm_uuid=UUID(LOPEZ)
+        )
 
     assert result.total_amount == "500.00"
     assert transactions.outcome == "committed"
@@ -37,7 +39,7 @@ def test_denied_request_is_rolled_back_and_logged(caplog: pytest.LogCaptureFixtu
     command = CreateBulkPaymentCommand.model_validate(bulk_payment(LOPEZ, payment(NAIR, "500.01")))
 
     with caplog.at_level(logging.INFO), pytest.raises(RequestDeniedError):
-        BulkPaymentsService(repository, transactions).create(command)
+        BulkPaymentsService(repository, transactions).create(command, caller_firm_uuid=UUID(LOPEZ))
 
     assert repository.applied == []
     assert transactions.outcome == "rolled back"
@@ -57,6 +59,25 @@ def test_unexpected_failure_is_logged_with_payer_and_total(
     command = CreateBulkPaymentCommand.model_validate(bulk_payment(LOPEZ, payment(NAIR, "500")))
 
     with caplog.at_level(logging.INFO), pytest.raises(ConnectionError):
-        BulkPaymentsService(BrokenRepository(FIRMS, transactions), transactions).create(command)
+        BulkPaymentsService(BrokenRepository(FIRMS, transactions), transactions).create(
+            command, caller_firm_uuid=UUID(LOPEZ)
+        )
 
     assert caplog.messages == [f"bulk payment failed payer={LOPEZ} payments=1 total=500.00"]
+
+
+def test_payment_from_another_firm_is_denied_before_locking(
+    caplog: pytest.LogCaptureFixture,
+) -> None:
+    transactions = FakeTransactionManager()
+    repository = FakePaymentsRepository(FIRMS, transactions)
+    command = CreateBulkPaymentCommand.model_validate(bulk_payment(LOPEZ, payment(NAIR, "1")))
+
+    with caplog.at_level(logging.INFO), pytest.raises(PermissionDeniedError):
+        BulkPaymentsService(repository, transactions).create(command, caller_firm_uuid=UUID(NAIR))
+
+    assert transactions.outcome is None
+    assert caplog.messages == [
+        f"bulk payment denied error_code=payer_is_not_caller caller={NAIR} "
+        f"payer={LOPEZ} payments=1 total=1.00"
+    ]
```

</details>

<details><summary>Tool result</summary>

```
from hashlib import sha256
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from tax_dom.auth.orm import ApiKeyRow
from tax_dom.payments.infra.orm import FirmRow


def hash_api_key(key: str) -> str:
    """A fast hash is enough: keys are long and random, so they cannot be guessed offline."""
    return sha256(key.encode()).hexdigest()


def find_firm_by_api_key(session: Session, key: str) -> UUID | None:
    firm_uuid = session.execute(
        select(FirmRow.uuid)
        .join(ApiKeyRow, ApiKeyRow.firm_id == FirmRow.id)
        .where(ApiKeyRow.key_hash == hash_api_key(key))
    ).scalar_one_or_none()
    return None if firm_uuid is None else UUID(firm_uuid)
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
from sqlalchemy import CheckConstraint, ForeignKey, Identity, Text
from sqlalchemy.orm import Mapped, mapped_column

from tax_dom.shared.db import Base


class ApiKeyRow(Base):
    """An API key of a firm; a firm may have several, which allows rotation."""

    __tablename__ = "api_keys"
    __table_args__ = (
        # Rejects a plain key stored by mistake.
        CheckConstraint("key_hash ~ '^[0-9a-f]{64}$'", name="key_hash_is_sha256"),
    )

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    firm_id: Mapped[int] = mapped_column(ForeignKey("firms.id"))
    key_hash: Mapped[str] = mapped_column(Text, unique=True)
from http import HTTPStatus

from fastapi import APIRouter

from tax_dom.auth.dependencies import CallerFirmUuidDep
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
        HTTPStatus.UNAUTHORIZED: {
            "model": ErrorDTO,
            "description": "The API key is missing or unknown.",
        },
        HTTPStatus.FORBIDDEN: {
            "model": ErrorDTO,
            "description": "The API key belongs to a firm other than the payer.",
        },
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
    command: CreateBulkPaymentCommand,
    caller_firm_uuid: CallerFirmUuidDep,
    service: BulkPaymentsServiceDep,
) -> BulkPaymentDTO:
    """Apply all payments of the request, or none of them.

    The `X-API-Key` header must hold a key of the paying firm.

    On **201** the money has already moved: the payer is debited and every payee is credited.

    On **422** nothing has changed; `error_code` tells why:
    - `invalid_request`: the body is malformed;
    - `self_payment`: the payer is also a payee;
    - `unknown_firm`: `details.firm_uuids` lists the firms that do not exist;
    - `insufficient_funds`: the balance is below `details.required_amount`.

    On **503** with `database_busy` nothing was applied and the request can be repeated; with
    `database_unavailable` the outcome is unknown.
    """
    return service.create(command, caller_firm_uuid=caller_firm_uuid)
import logging
from uuid import UUID

from tax_dom.payments.commands import CreateBulkPaymentCommand
from tax_dom.payments.domain import settle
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
        self, command: CreateBulkPaymentCommand, *, caller_firm_uuid: UUID
    ) -> BulkPaymentDTO:
        """Apply all payments in one transaction.

        Raise ``PermissionDeniedError`` if the caller is not the payer and ``RequestDeniedError``
        if the request breaks a payment rule.
        """
        firm_uuids = {command.payer_firm_uuid, *(p.payee_firm_uuid for p in command.payments)}
        outcome = "failed"
        try:
            if caller_firm_uuid != command.payer_firm_uuid:
                raise PermissionDeniedError(
                    error_code="payer_is_not_caller",
                    message="A firm can only pay from its own balance.",
                )
            with self._transactions.begin():
                firms = self._repository.lock_firms(firm_uuids)
                settlement = settle(command, firms)
                bulk_payment = self._repository.apply(command, settlement)
            # Set after the block: only now is the transaction committed.
            outcome = f"applied id={bulk_payment.id}"
        except RequestDeniedError as error:
            outcome = f"denied error_code={error.error_code}"
            raise
        except PermissionDeniedError as error:
            outcome = f"denied error_code={error.error_code} caller={caller_firm_uuid}"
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
from collections.abc import Collection
from contextlib import AbstractContextManager
from typing import Protocol
from uuid import UUID

from tax_dom.payments.commands import CreateBulkPaymentCommand
from tax_dom.payments.domain import BulkPayment, Firm, Settlement


class PaymentsRepository(Protocol):
    def lock_firms(self, uuids: Collection[UUID]) -> list[Firm]:
        """Return the existing firms, locked until the end of the transaction.

        Locks are always taken in the order of firm ids: requests that share firms then wait
        for each other instead of deadlocking.
        """
        ...

    def apply(self, command: CreateBulkPaymentCommand, settlement: Settlement) -> BulkPayment:
        """Move the money and store the payments; the firms must be locked."""
        ...


class TransactionManager(Protocol):
    def begin(self) -> AbstractContextManager[object]:
        """Commit when the block succeeds, roll back when it raises."""
        ...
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
        message="The database is unavailable. It is unknown whether the request was applied.",
    )


def _handle_unexpected_error(_: Request, __: Exception) -> JSONResponse:
    # Starlette re-raises the exception after responding, so the server logs the traceback.
    return _error_response(
        HTTPStatus.INTERNAL_SERVER_ERROR,
        error_code="internal_error",
        message="Unexpected server error.",
    )
from collections.abc import Mapping


class AppError(Exception):
    """Base class for expected failures that are reported to the client."""

    def __init__(
        self, *, error_code: str, message: str, details: Mapping[str, object] | None = None
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.details = dict(details or {})


class RequestDeniedError(AppError):
    """The request is well-formed but cannot be fulfilled; nothing was applied."""


class AuthenticationError(AppError):
    """The caller did not prove who it is."""


class PermissionDeniedError(AppError):
    """The caller is known but may not do this."""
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
All checks passed!
48 files already formatted
0 errors, 0 warnings, 0 informations
Success: no issues found in 46 source files
........................................................................ [ 60%]
................................................                         [100%]
120 passed in 4.83s
```

</details>

## Claude · 20:46:28

Проверки зелёные. Теперь проверю спорные места на практике: мутации в копии проекта и нестандартные запросы.

### Tool call: Bash · Probe edge cases and mutate a scratch copy of the project · 20:46:37

```shell
S=/private/tmp/claude-501/s/373540378160/scratchpad/mut; mkdir -p $S; git archive HEAD | tar -x -C $S; cd $S
cat > tests/payments/test_probe.py <<'E'
import logging
import pytest
from fastapi.testclient import TestClient
from tax_dom.main import create_app
from tax_dom.shared.settings import Settings
from tests.payments.sample import *
def test_probe(client, db, caplog):
    caplog.set_level(logging.INFO)
    def go(name, **k):
        r = client.post("/bulk-payments", **k); print(name, r.status_code, r.text[:230])
    J={"content-type":"application/json"}
    go("badjson nokey", content=b"{", headers=J)
    go("badutf8 nokey", content=b'{"a":"\xff"}', headers=J)
    go("empty body nokey", content=b"", headers=J)
    go("fields nokey", json={"payments":"x"})
    go("nonascii key", json=SAMPLE_REQUEST, headers={"X-API-Key": "ключ".encode()})
    go("latin key", json=SAMPLE_REQUEST, headers={"X-API-Key": b"\xff\xfe"})
    go("unknown payer", json=bulk_payment(UNKNOWN, payment(NAIR,"1")), headers={"X-API-Key":API_KEYS[LOPEZ]})
    go("bad fields key", json={}, headers={"X-API-Key":API_KEYS[LOPEZ]})
    print("LOG", caplog.messages)
    s=client.get("/openapi.json").json(); print(s["components"].get("securitySchemes"), s["paths"]["/bulk-payments"]["post"].get("security"))
def test_down(caplog):
    caplog.set_level(logging.INFO)
    with TestClient(create_app(Settings.model_validate({"database_url":"postgresql+psycopg://u:p@localhost:1/x"}))) as c:
        r=pay(c, SAMPLE_REQUEST); print("DOWN", r.status_code, r.text)
    print("LOG", [m for m in caplog.messages])
E
uv run pytest -q -s tests/payments/test_probe.py 2>&1 | tail -40; rm tests/payments/test_probe.py
cp -r src orig
m(){ echo "=== $1"; uv run pytest -q 2>&1 | tail -12; rm -rf src; cp -r orig src; }
perl -0pi -e 's/with session\.begin\(\):/if True:/' src/tax_dom/auth/dependencies.py; m "no begin in auth"
perl -0pi -e 's/if caller_firm_uuid != command\.payer_firm_uuid:/if False:/' src/tax_dom/payments/service.py; m "no 403 check"
perl -0pi -e 's/with session\.begin\(\):/if True:/; s/    return firm_uuid\n/    session.connection()\n    return firm_uuid\n/' src/tax_dom/auth/dependencies.py
perl -0pi -e 's/with self\._transactions\.begin\(\):/self._transactions.rollback() if hasattr(self._transactions, "rollback") else None\n            with self._transactions.begin():/' src/tax_dom/payments/service.py; m "auth holds connection until handler"
```

### Tool call: Bash · Read the README, test layout and API key usages · 20:46:38

```shell
cat README.md; ls -R tests | grep -v pyc; grep -n "unreachable" -B3 -A22 tests/payments/test_api.py; grep -rn "ApiKeyRow\|api_keys" tests migrations src --include=*.py | head -30
```

<details><summary>Tool result</summary>

```
warning: `VIRTUAL_ENV=/Users/nikitarozkov/PycharmProjects/tax_dom/.venv` does not match the project environment path `.venv` and will be ignored; use `--active` to target the active environment instead
Using CPython 3.14.10
Creating virtual environment at: .venv
   Building tax-dom @ file:///private/tmp/claude-501/s/373540378160/scratchpad/mut
      Built tax-dom @ file:///private/tmp/claude-501/s/373540378160/scratchpad/mut
Installed 46 packages in 166ms
badjson nokey 422 {"error_code":"invalid_request","message":"The request is malformed.","details":{"errors":[{"location":["body",1],"type":"json_invalid","message":"JSON decode error"}]}}
badutf8 nokey 422 {"error_code":"invalid_request","message":"The request is malformed.","details":{}}
empty body nokey 401 {"error_code":"invalid_api_key","message":"The X-API-Key header is missing or unknown.","details":{}}
fields nokey 401 {"error_code":"invalid_api_key","message":"The X-API-Key header is missing or unknown.","details":{}}
nonascii key 401 {"error_code":"invalid_api_key","message":"The X-API-Key header is missing or unknown.","details":{}}
latin key 401 {"error_code":"invalid_api_key","message":"The X-API-Key header is missing or unknown.","details":{}}
unknown payer 403 {"error_code":"payer_is_not_caller","message":"A firm can only pay from its own balance.","details":{}}
bad fields key 422 {"error_code":"invalid_request","message":"The request is malformed.","details":{"errors":[{"location":["body","payer_firm_uuid"],"type":"missing","message":"Field required"},{"location":["body","payments"],"type":"missing","messa
LOG ['HTTP Request: POST http://testserver/bulk-payments "HTTP/1.1 422 Unprocessable Content"', 'HTTP Request: POST http://testserver/bulk-payments "HTTP/1.1 422 Unprocessable Content"', 'HTTP Request: POST http://testserver/bulk-payments "HTTP/1.1 401 Unauthorized"', 'HTTP Request: POST http://testserver/bulk-payments "HTTP/1.1 401 Unauthorized"', 'HTTP Request: POST http://testserver/bulk-payments "HTTP/1.1 401 Unauthorized"', 'HTTP Request: POST http://testserver/bulk-payments "HTTP/1.1 401 Unauthorized"', 'bulk payment denied error_code=payer_is_not_caller caller=8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10 payer=00000000-0000-4000-8000-000000000000 payments=1 total=1.00', 'HTTP Request: POST http://testserver/bulk-payments "HTTP/1.1 403 Forbidden"', 'HTTP Request: POST http://testserver/bulk-payments "HTTP/1.1 422 Unprocessable Content"']
{'APIKeyHeader': {'type': 'apiKey', 'description': 'API key of the paying firm.', 'in': 'header', 'name': 'X-API-Key'}} [{'APIKeyHeader': []}]
.DOWN 503 {"error_code":"database_unavailable","message":"The database is unavailable. It is unknown whether the request was applied.","details":{}}
LOG ['database failure: OperationalError: connection failed: connection to server at "127.0.0.1", port 1 failed: Connection refused\n\tIs the server running on that host and accepting TCP/IP connections?\nMultiple connection attempts failed. All failures were:\n- host: \'localhost\', port: 1, hostaddr: \'::1\': connection failed: connection to server at "::1", port 1 failed: Connection refused\n\tIs the server running on that host and accepting TCP/IP connections?\n- host: \'localhost\', port: 1, hostaddr: \'127.0.0.1\': connection failed: connection to server at "127.0.0.1", port 1 failed: Connection refused\n\tIs the server running on that host and accepting TCP/IP connections?', 'HTTP Request: POST http://testserver/bulk-payments "HTTP/1.1 503 Service Unavailable"']
.
2 passed in 1.49s
=== no begin in auth
FAILED tests/payments/test_api.py::test_largest_request_is_applied - sqlalche...
FAILED tests/payments/test_api.py::test_request_for_the_whole_balance_is_applied
FAILED tests/payments/test_api.py::test_denied_request_changes_nothing[one-cent-short]
FAILED tests/payments/test_api.py::test_denied_request_changes_nothing[unknown-payee]
FAILED tests/payments/test_api.py::test_denied_request_changes_nothing[self-payment]
FAILED tests/payments/test_api.py::test_created_at_is_the_time_of_the_transfer_not_of_the_wait
FAILED tests/payments/test_api.py::test_locked_firm_returns_503_and_changes_nothing
FAILED tests/payments/test_api.py::test_more_requests_than_connections_do_not_stall_the_pool
FAILED tests/payments/test_concurrency.py::test_simultaneous_requests_cannot_spend_the_same_money
FAILED tests/payments/test_concurrency.py::test_firms_are_locked_in_id_order_whoever_pays
FAILED tests/payments/test_concurrency.py::test_firms_paying_each_other_do_not_deadlock
13 failed, 107 passed in 70.53s (0:01:10)
=== no 403 check
    
>       with caplog.at_level(logging.INFO), pytest.raises(PermissionDeniedError):
                                            ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E       Failed: DID NOT RAISE PermissionDeniedError

tests/payments/test_service.py:76: Failed
------------------------------ Captured log call -------------------------------
INFO     tax_dom.payments.service:service.py:54 bulk payment applied id=1 payer=8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10 payments=1 total=1.00
=========================== short test summary info ============================
FAILED tests/payments/test_api.py::test_api_key_of_another_firm_returns_403
FAILED tests/payments/test_service.py::test_payment_from_another_firm_is_denied_before_locking
2 failed, 118 passed in 4.79s
=== auth holds connection until handler
WARNING  tax_dom.shared.error_handlers:error_handlers.py:130 database failure: TimeoutError: QueuePool limit of size 2 overflow 0 reached, connection timed out, timeout 2.00 (Background on this error at: https://sqlalche.me/e/21/3o7r)
WARNING  tax_dom.shared.error_handlers:error_handlers.py:130 database failure: TimeoutError: QueuePool limit of size 2 overflow 0 reached, connection timed out, timeout 2.00 (Background on this error at: https://sqlalche.me/e/21/3o7r)
WARNING  tax_dom.shared.error_handlers:error_handlers.py:130 database failure: TimeoutError: QueuePool limit of size 2 overflow 0 reached, connection timed out, timeout 2.00 (Background on this error at: https://sqlalche.me/e/21/3o7r)
WARNING  tax_dom.shared.error_handlers:error_handlers.py:130 database failure: TimeoutError: QueuePool limit of size 2 overflow 0 reached, connection timed out, timeout 2.00 (Background on this error at: https://sqlalche.me/e/21/3o7r)
WARNING  tax_dom.shared.error_handlers:error_handlers.py:130 database failure: TimeoutError: QueuePool limit of size 2 overflow 0 reached, connection timed out, timeout 2.00 (Background on this error at: https://sqlalche.me/e/21/3o7r)
WARNING  tax_dom.shared.error_handlers:error_handlers.py:130 database failure: TimeoutError: QueuePool limit of size 2 overflow 0 reached, connection timed out, timeout 2.00 (Background on this error at: https://sqlalche.me/e/21/3o7r)
WARNING  tax_dom.shared.error_handlers:error_handlers.py:130 database failure: TimeoutError: QueuePool limit of size 2 overflow 0 reached, connection timed out, timeout 2.00 (Background on this error at: https://sqlalche.me/e/21/3o7r)
WARNING  tax_dom.shared.error_handlers:error_handlers.py:130 database failure: IdleInTransactionSessionTimeout: terminating connection due to idle-in-transaction timeout
WARNING  tax_dom.shared.error_handlers:error_handlers.py:130 database failure: IdleInTransactionSessionTimeout: terminating connection due to idle-in-transaction timeout
=========================== short test summary info ============================
FAILED tests/payments/test_api.py::test_more_requests_than_connections_do_not_stall_the_pool
1 failed, 119 passed in 58.97s
Shell cwd was reset to /Users/nikitarozkov/PycharmProjects/tax_dom
```

</details>

<details><summary>Tool result</summary>

```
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
  felt wrong, so each firm has its own API key (`X-API-Key` header) and can only pay from its own
  balance. A missing or unknown key gives 401, a key of another firm gives 403.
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
__init__.py
conftest.py
payments
shared
test_migrations.py


tests/payments:
__init__.py
conftest.py
database.py
fakes.py
sample.py
test_api.py
test_commands.py
test_concurrency.py
test_domain.py
test_money.py
test_schema.py
test_service.py


tests/shared:
__init__.py
test_db.py
test_error_handlers.py
test_settings.py

203-    assert "SELECT" not in caplog.text
204-
205-
206:def test_unreachable_database_returns_503_with_unknown_outcome() -> None:
207-    settings = Settings.model_validate(
208-        {"database_url": "postgresql+psycopg://user:s3cret@127.0.0.1:1/app"}
209-    )
210-
211-    with TestClient(create_app(settings)) as client:
212-        response = pay(client, SAMPLE_REQUEST)
213-
214-    assert response.status_code == 503
215-    assert response.json()["error_code"] == "database_unavailable"
216-
217-
218-def test_more_requests_than_connections_do_not_stall_the_pool(
219-    database_url: str, db: Engine
220-) -> None:
221-    settings = Settings.model_validate(
222-        {"database_url": database_url, "db_pool_size": 2, "db_pool_timeout_seconds": 2}
223-    )
224-    request = bulk_payment(PINECREST, payment(NAIR, "1"))
225-
226-    with TestClient(create_app(settings)) as client, ThreadPoolExecutor(20) as executor:
227-        futures = [executor.submit(pay, client, request) for _ in range(60)]
228-        responses = [future.result() for future in futures]
tests/conftest.py:59:            text("TRUNCATE firms, bulk_payments, payments, api_keys RESTART IDENTITY")
tests/test_migrations.py:37:        "api_keys",
tests/payments/test_concurrency.py:54:        connection.execute(text("DELETE FROM api_keys WHERE firm_id = 3"))
tests/payments/conftest.py:7:from tax_dom.auth.api_keys import hash_api_key
tests/payments/conftest.py:23:                "INSERT INTO api_keys (firm_id, key_hash) SELECT id, :hash FROM firms "
tests/payments/test_schema.py:90:            "INSERT INTO api_keys (firm_id, key_hash) VALUES (1, 'plain-key')",
tests/payments/test_schema.py:91:            "ck_api_keys_key_hash_is_sha256",
migrations/versions/0001_create_payment_tables.py:32:        "api_keys",
migrations/versions/0001_create_payment_tables.py:37:            "key_hash ~ '^[0-9a-f]{64}$'", name=op.f("ck_api_keys_key_hash_is_sha256")
migrations/versions/0001_create_payment_tables.py:39:        sa.ForeignKeyConstraint(["firm_id"], ["firms.id"], name=op.f("fk_api_keys_firm_id_firms")),
migrations/versions/0001_create_payment_tables.py:40:        sa.PrimaryKeyConstraint("id", name=op.f("pk_api_keys")),
migrations/versions/0001_create_payment_tables.py:41:        sa.UniqueConstraint("key_hash", name=op.f("uq_api_keys_key_hash")),
migrations/versions/0001_create_payment_tables.py:115:    op.drop_table("api_keys")
src/tax_dom/auth/api_keys.py:7:from tax_dom.auth.orm import ApiKeyRow
src/tax_dom/auth/api_keys.py:19:        .join(ApiKeyRow, ApiKeyRow.firm_id == FirmRow.id)
src/tax_dom/auth/api_keys.py:20:        .where(ApiKeyRow.key_hash == hash_api_key(key))
src/tax_dom/auth/orm.py:7:class ApiKeyRow(Base):
src/tax_dom/auth/orm.py:10:    __tablename__ = "api_keys"
src/tax_dom/auth/dependencies.py:7:from tax_dom.auth.api_keys import find_firm_by_api_key
```

</details>

## Claude · 20:49:14

## Ревью `feat/api-key-auth`: блокирующих проблем нет, сливать можно

`ruff`, `pyright` и `mypy` без замечаний, все 120 тестов проходят. Есть четыре мелких замечания. В репозитории я ничего не менял: поломки кода проверял в отдельной копии.

### Ваши четыре пункта
1. **Разделение ролей:** верно. 403 возникает до открытия транзакции платежа и до блокировок. Если убрать проверку, падают два теста: API и сервиса.
2. **Транзакция проверки ключа:** верно, и тесты это защищают.
   - Без `session.begin()` падают 13 тестов.
   - Если держать соединение до хендлера, падает `test_more_requests_than_connections_do_not_stall_the_pool` с таймаутами пула. Значит, риск был реальным.
3. **422 на битый JSON без ключа:** согласен, можно оставить. Ответ говорит только о синтаксисе JSON. Пустое тело и ошибки в полях без ключа дают 401.
4. **`auth` читает `FirmRow`:** приемлемо, один `JOIN` лучше лишнего порта. Но теперь модули зависят друг от друга: `payments/api.py` → `auth` → `payments/infra/orm.py`. Циклического импорта нет.

Ещё проверил:
- Ключ не в ASCII даёт 401, а не 500.
- Для чужого и несуществующего плательщика ответ одинаковый (403), поэтому по нему нельзя узнать, какие фирмы есть в базе.
- Схема ключа видна в OpenAPI.

### Замечания (все мелкие)
1. **Нет кодов 401 и 403 в докстринге** (`src/tax_dom/payments/api.py:42`). Для 422 и 503 `error_code` перечислены, а `invalid_api_key` и `payer_is_not_caller` нет. По CLAUDE.md коды ошибок должны быть в докстринге.
2. **Пункты 3 и 4 не записаны в документации.** Исключение для битого JSON стоит добавить в CLAUDE.md рядом с «401 приходит раньше проверки полей тела» и в README, а чтение `firms` из `auth` — в правила зависимостей CLAUDE.md.
3. **Тест недоступной БД теперь проверяет другое** (`tests/payments/test_api.py:206`). Запрос падает уже на проверке ключа и до платежа не доходит, поэтому «исход неизвестен» здесь лишь осторожная формулировка. Стоит добавить тест, где связь рвётся после проверки ключа, во время платежа: ответ `database_unavailable`, в логе строка `failed` с плательщиком.
4. **README, раздел Approach:** там сказано, что `POST /bulk-payments` делает всё в одной транзакции. Теперь перед ней есть короткая читающая транзакция проверки ключа, достаточно одной фразы.

Все четыре можно исправить одним-двумя небольшими коммитами в эту же ветку.

Внести эти правки в `feat/api-key-auth`?

## User · 20:49:45

внеси

### Tool call: Bash · Check the branch and read the places to edit · 20:49:48

```shell
git status --short; git branch --show-current; cat tests/payments/database.py; sed -n 1,12p tests/payments/test_api.py; sed -n 184,216p tests/payments/test_api.py; grep -n "401 приходит\|Доменная модель отдельно\|api.py. не импортирует" -A3 CLAUDE.md
```

<details><summary>Tool result</summary>

```
feat/api-key-auth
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


def test_locked_firm_returns_503_and_changes_nothing(
    database_url: str, db: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    settings = Settings.model_validate({"database_url": database_url, "db_lock_timeout_ms": 100})

    with TestClient(create_app(settings)) as client, db.begin() as other_transaction:
        other_transaction.execute(
            text("SELECT id FROM firms WHERE uuid = :uuid FOR UPDATE"), {"uuid": LOPEZ}
        )
        with caplog.at_level(logging.INFO, logger="tax_dom"):
            response = pay(client, SAMPLE_REQUEST)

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
        response = pay(client, SAMPLE_REQUEST)

    assert response.status_code == 503
    assert response.json()["error_code"] == "database_unavailable"

68:- 401 приходит раньше проверки полей тела: посторонний не узнаёт ничего о формате.
69-- Сид создаёт демо-ключи трёх фирм. Они указаны в README вместе с готовым `curl`, чтобы
70-  проверяющий мог сразу отправить пример.
71-
--
360:- `api.py` не импортирует `infra/`, ORM и `Session`. Сервис не знает про FastAPI.
361:- Доменная модель отдельно от ORM: репозиторий принимает/возвращает доменные
362-  объекты, а не `*Row`. Маппинг — явный, без `**row.__dict__`.
363-- Циклический импорт — признак неверных границ; не лечи импортом внутри функции,
364-  кроме `TYPE_CHECKING`.
```

</details>

### Tool call: Bash · Apply the four fixes, then run all checks and a mutation check in parallel · 20:50:01

```shell
cat > /private/tmp/claude-501/s/373540378160/scratchpad/edit.py <<'E'
from pathlib import Path
def sub(path, *pairs):
    p = Path(path); s = p.read_text()
    for a, b in pairs:
        assert s.count(a) == 1, (path, a)
        s = s.replace(a, b)
    p.write_text(s)

sub("src/tax_dom/payments/api.py", ("""    On **422** nothing has changed; `error_code` tells why:
""", """    On **401** (`invalid_api_key`) the key is missing or unknown; on **403**
    (`payer_is_not_caller`) it belongs to a firm other than the payer. Nothing has changed.

    On **422** nothing has changed; `error_code` tells why:
"""))
sub("CLAUDE.md", ("""посторонний не узнаёт ничего о формате.
""", """посторонний не узнаёт ничего о формате.
  Исключение — неразбираемый JSON: FastAPI читает его до зависимостей, поэтому и без ключа
  ответ 422. Он говорит только о синтаксисе JSON, поэтому оставлено так.
"""), ("""- Циклический импорт — признак""", """- Осознанное исключение: `auth/api_keys.py` читает `FirmRow` из `payments/infra/orm.py`, чтобы
  одним запросом получить UUID фирмы по ключу. Только чтение; порт ради этого не заводим.
- Циклический импорт — признак"""))
sub("README.md", ("""`POST /bulk-payments` does everything in one short database transaction:
""", """The API key is checked first, in a short read-only transaction of its own. Then
`POST /bulk-payments` moves the money in one short database transaction:
"""), ("No transaction is open yet.", "No transaction is open at this point."),
("""a key of another firm gives 403.
""", """a key of another firm gives 403.
  The key is checked before the fields of the body, so a stranger learns nothing about the format.
  Only a body that is not valid JSON gives 422 even without a key, because the framework parses
  JSON first.
"""))
sub("tests/payments/test_api.py", ("def test_unreachable_database_returns_503_with_unknown_outcome() -> None:",
'''def test_connection_lost_during_payment_returns_503_and_logs_the_payer(
    client: TestClient, db: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    with (
        caplog.at_level(logging.INFO, logger="tax_dom"),
        ThreadPoolExecutor(1) as executor,
        db.begin() as other_transaction,
    ):
        other_transaction.execute(text("SELECT id FROM firms FOR UPDATE"))
        future = executor.submit(pay, client, SAMPLE_REQUEST)
        # The API key is already checked: the request waits for the locks of the payment.
        wait_for_blocked_queries(db, 1)
        other_transaction.execute(
            text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE wait_event_type = 'Lock' AND datname = current_database()"
            )
        )
        response = future.result()

    assert response.status_code == 503
    assert response.json()["error_code"] == "database_unavailable"
    assert f"bulk payment failed payer={PINECREST}" in caplog.text
    assert read_balances(db) == BALANCES


def test_unreachable_database_returns_503() -> None:'''))
E
uv run python /private/tmp/claude-501/s/373540378160/scratchpad/edit.py && uv run ruff format . && uv run ruff check . 
M=/private/tmp/claude-501/s/373540378160/scratchpad/mut
cp tests/payments/test_api.py $M/tests/payments/test_api.py
perl -0pi -e 's/outcome = "failed"/outcome = "applied"/' $M/src/tax_dom/payments/service.py
L=$M/logs; mkdir -p $L
uv run pyright >$L/pyright 2>&1 & uv run mypy >$L/mypy 2>&1 & uv run pytest -q >$L/pytest 2>&1 &
(cd $M && uv run pytest -q tests/payments/test_api.py -k connection_lost >$L/mutation 2>&1) &
wait; tail -n 6 $L/*; git diff --stat; git diff README.md CLAUDE.md
```

<details><summary>Tool result</summary>

```
48 files left unchanged
All checks passed!
==> /private/tmp/claude-501/s/373540378160/scratchpad/mut/logs/mutation <==
INFO     tax_dom.payments.service:service.py:54 bulk payment applied payer=3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41 payments=3 total=13251.25
WARNING  tax_dom.shared.error_handlers:error_handlers.py:130 database failure: AdminShutdown: terminating connection due to administrator command
CONTEXT:  while locking tuple (0,1) in relation "firms"
=========================== short test summary info ============================
FAILED tests/payments/test_api.py::test_connection_lost_during_payment_returns_503_and_logs_the_payer
1 failed, 18 deselected in 1.59s

==> /private/tmp/claude-501/s/373540378160/scratchpad/mut/logs/mypy <==
Success: no issues found in 46 source files

==> /private/tmp/claude-501/s/373540378160/scratchpad/mut/logs/pyright <==
0 errors, 0 warnings, 0 informations

==> /private/tmp/claude-501/s/373540378160/scratchpad/mut/logs/pytest <==
........................................................................ [ 59%]
.................................................                        [100%]
121 passed in 5.00s
 CLAUDE.md                   |  4 ++++
 README.md                   |  8 ++++++--
 src/tax_dom/payments/api.py |  3 +++
 tests/payments/test_api.py  | 28 +++++++++++++++++++++++++++-
 4 files changed, 40 insertions(+), 3 deletions(-)
diff --git a/CLAUDE.md b/CLAUDE.md
index 02ed5a0..c41b743 100644
--- a/CLAUDE.md
+++ b/CLAUDE.md
@@ -66,6 +66,8 @@ Python 3.14, `uv`, src-layout (`src/tax_dom/`). Модульная гексаг
 - Реализация — одна зависимость и небольшой файл запроса, **без** портов и сервиса.
   Зависимость отвечает «кто это» (401), сервис — «можно ли ему» (403, до блокировок).
 - 401 приходит раньше проверки полей тела: посторонний не узнаёт ничего о формате.
+  Исключение — неразбираемый JSON: FastAPI читает его до зависимостей, поэтому и без ключа
+  ответ 422. Он говорит только о синтаксисе JSON, поэтому оставлено так.
 - Сид создаёт демо-ключи трёх фирм. Они указаны в README вместе с готовым `curl`, чтобы
   проверяющий мог сразу отправить пример.
 
@@ -360,6 +362,8 @@ tests/                      # mirrors src/tax_dom
 - `api.py` не импортирует `infra/`, ORM и `Session`. Сервис не знает про FastAPI.
 - Доменная модель отдельно от ORM: репозиторий принимает/возвращает доменные
   объекты, а не `*Row`. Маппинг — явный, без `**row.__dict__`.
+- Осознанное исключение: `auth/api_keys.py` читает `FirmRow` из `payments/infra/orm.py`, чтобы
+  одним запросом получить UUID фирмы по ключу. Только чтение; порт ради этого не заводим.
 - Циклический импорт — признак неверных границ; не лечи импортом внутри функции,
   кроме `TYPE_CHECKING`.
 
diff --git a/README.md b/README.md
index 7ed33f0..9a0c4ec 100644
--- a/README.md
+++ b/README.md
@@ -17,9 +17,10 @@ payment is applied, or none is.
 
 ## Approach
 
-`POST /bulk-payments` does everything in one short database transaction:
+The API key is checked first, in a short read-only transaction of its own. Then
+`POST /bulk-payments` moves the money in one short database transaction:
 
-1. Validate the body and convert the amounts to integer cents. No transaction is open yet.
+1. Validate the body and convert the amounts to integer cents. No transaction is open at this point.
 2. Lock the payer and all payees with one `SELECT ... ORDER BY id FOR UPDATE`.
 3. Apply the rules to the locked rows: no payment to itself, all firms exist, the balance covers
    the total. If any rule fails, roll back and answer 422.
@@ -50,6 +51,9 @@ the rules can be tested without a database and the locking code can be reviewed
 - The brief does not mention access control. Moving money for anyone who knows a firm's UUID
   felt wrong, so each firm has its own API key (`X-API-Key` header) and can only pay from its own
   balance. A missing or unknown key gives 401, a key of another firm gives 403.
+  The key is checked before the fields of the body, so a stranger learns nothing about the format.
+  Only a body that is not valid JSON gives 422 even without a key, because the framework parses
+  JSON first.
 - The brief sets no limit on the number of payments. We accept up to 1000 per request, so that
   a single request cannot hold locks on many firms for long.
 - An amount has at most 12 digits before the decimal point, so the total of the largest request
```

</details>

### Tool call: Bash · Commit the fixes in two commits · 20:50:10

```shell
A="Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>"
git add tests/payments/test_api.py && git commit -qm "test: cover a connection lost during the payment" -m "$A" &&
git add src/tax_dom/payments/api.py README.md CLAUDE.md && git commit -qm "docs: describe 401 and 403 and the limits of the API key check" -m "$A"
git status --short; git log --oneline -4
```

<details><summary>Tool result</summary>

```
ed5081d docs: describe 401 and 403 and the limits of the API key check
d3db6da test: cover a connection lost during the payment
45eca08 docs: describe the API key check
08e2c5c feat: require an API key of the paying firm
```

</details>

## Claude · 20:50:14

Все четыре правки внесены в `feat/api-key-auth` двумя коммитами, без push. `ruff`, `pyright` и `mypy` без замечаний, 121 тест проходит.

**`d3db6da`, тест**
- Новый тест обрывает соединение, когда ключ уже проверен и платёж ждёт блокировку. Он проверяет ответ 503 `database_unavailable`, строку `failed` с плательщиком в логе и неизменные балансы.
- Я проверил его поломкой: если исход в логе неверный, тест падает.
- Обрыв происходит до commit. Сам обрыв во время commit тестом по-прежнему не покрыт.
- Старый тест недоступной БД остался, но теперь называется `test_unreachable_database_returns_503`: до платежа он не доходит.

**`ed5081d`, документация**
- **Докстринг эндпоинта:** добавлены 401 `invalid_api_key` и 403 `payer_is_not_caller`.
- **README:** проверка ключа описана как отдельная короткая читающая транзакция. Указано, что битый JSON даёт 422 и без ключа.
- **CLAUDE.md:** записаны два осознанных исключения: 422 на битый JSON и чтение `FirmRow` из `auth`.

Статус этапа 7 в CLAUDE.md я оставил «на ревью», его нужно сменить на «готово» при слиянии.

Слить `feat/api-key-auth` в локальную ветку `main` через `--no-ff`?
