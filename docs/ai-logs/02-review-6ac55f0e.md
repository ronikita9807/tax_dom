# Review session `6ac55f0e-8fdf-45ba-851a-b5c7d83aeb79`

Times are in UTC.

## User · 19:44:14

Так, этот чат у нас будет для проведения ревью тех изменений, которые реализованы в этой ветке. Ну, в ветке, которая на текущий момент будет тут открыта. Вот, собственно, проведи ревью pull request.

### Tool call: Bash · Show branch commits and diff against main · 19:44:16

```shell
git log --oneline main..HEAD; git diff --stat main...HEAD; git diff main...HEAD -- . ':!uv.lock'
```

### Tool call: Bash · Run linters, type checkers and tests · 19:44:17

```shell
git ls-files; cat pyproject.toml .gitignore; uv run ruff check .; uv run ruff format --check .; uv run pyright; uv run mypy; uv run pytest -q 2>&1 | tail -30
```

<details><summary>Tool result</summary>

```
290acf8 docs: record threading and connection pool rules
ba533a6 feat: add app factory, settings and database sessions
9a2f49f feat: add a uniform error response
 CLAUDE.md                            |   6 +-
 pyproject.toml                       |  10 +-
 src/tax_dom/main.py                  |  33 +++
 src/tax_dom/shared/__init__.py       |   0
 src/tax_dom/shared/db.py             |  23 ++
 src/tax_dom/shared/dependencies.py   |  15 +
 src/tax_dom/shared/error_handlers.py |  80 ++++++
 src/tax_dom/shared/exceptions.py     |  17 ++
 src/tax_dom/shared/settings.py       |  35 +++
 tests/conftest.py                    |  24 ++
 tests/shared/__init__.py             |   0
 tests/shared/test_db.py              |  51 ++++
 tests/shared/test_error_handlers.py  |  76 ++++++
 tests/shared/test_settings.py        |  36 +++
 uv.lock                              | 513 +++++++++++++++++++++++++++++++++++
 15 files changed, 917 insertions(+), 2 deletions(-)
diff --git a/CLAUDE.md b/CLAUDE.md
index 5ffc3ef..de815a1 100644
--- a/CLAUDE.md
+++ b/CLAUDE.md
@@ -248,6 +248,7 @@ src/tax_dom/
   auth/                     # API key -> firm
   shared/
     exceptions.py           # domain exception hierarchy
+    error_handlers.py       # exception -> HTTP mapping, the single error body
     db.py                   # engine, sessionmaker, Base, naming convention
     dependencies.py         # get_session (yield), get_settings
     settings.py             # pydantic-settings Settings
@@ -331,7 +332,10 @@ tests/                      # mirrors src/tax_dom
 - Роутеры тонкие: распарсить вход → вызвать сервис → вернуть DTO.
 - **Хендлеры — обычный `def`:** проект синхронный, ввод-вывод только в БД. FastAPI
   выполняет `def` в пуле потоков, event loop не блокируется. Обращаться к БД из `async def`
-  запрещено. Размер пула соединений согласован с числом потоков воркера.
+  запрещено. Число потоков воркера равно размеру пула соединений (`create_app()`).
+- **Не держать соединение между зависимостью и хендлером:** они выполняются в разных
+  потоках, и под нагрузкой запросы с соединением ждали бы потоков, занятых ожиданием
+  соединения. Зависимость, читающая БД (проверка API-ключа), завершает свою транзакцию.
 - `response_model` / аннотация возврата у каждого роута; явный `status_code`
   (201 на создание, 204 без тела); `responses=` для ошибок.
 - Параметры — через `Annotated[..., Path(...)]`, `Query(...)` с ограничениями.
diff --git a/pyproject.toml b/pyproject.toml
index 689b28c..10e9ba0 100644
--- a/pyproject.toml
+++ b/pyproject.toml
@@ -7,7 +7,13 @@ authors = [
     { name = "ronikita9807", email = "48828672+ronikita9807@users.noreply.github.com" }
 ]
 requires-python = ">=3.14,<3.15"
-dependencies = []
+dependencies = [
+    "fastapi>=0.168.4",
+    "psycopg[binary]>=3.3.10",
+    "pydantic-settings>=2.16.4",
+    "sqlalchemy>=2.1.10",
+    "uvicorn>=0.58.0",
+]
 
 [build-system]
 requires = ["uv_build>=0.13.10,<0.14.0"]
@@ -15,10 +21,12 @@ build-backend = "uv_build"
 
 [dependency-groups]
 dev = [
+    "httpx2>=2.18.1",
     "mypy>=2.5.0",
     "pyright>=1.1.414",
     "pytest>=9.2.0",
     "ruff>=0.17.8",
+    "testcontainers[postgres]>=4.15.0",
 ]
 
 [tool.ruff]
diff --git a/src/tax_dom/main.py b/src/tax_dom/main.py
new file mode 100644
index 0000000..26acb63
--- /dev/null
+++ b/src/tax_dom/main.py
@@ -0,0 +1,33 @@
+from collections.abc import AsyncGenerator
+from contextlib import asynccontextmanager
+
+from anyio.to_thread import current_default_thread_limiter
+from fastapi import FastAPI
+from sqlalchemy.orm import sessionmaker
+
+from tax_dom.shared.db import build_engine
+from tax_dom.shared.error_handlers import register_error_handlers
+from tax_dom.shared.settings import Settings, get_settings
+
+
+def create_app(settings: Settings | None = None) -> FastAPI:
+    """Build the application; run it with ``uvicorn --factory tax_dom.main:create_app``."""
+    app_settings = settings or get_settings()
+
+    @asynccontextmanager
+    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
+        # Handlers run in this thread pool and each needs at most one connection. With more
+        # threads than connections the surplus would only wait for the pool and time out.
+        current_default_thread_limiter().total_tokens = (
+            app_settings.db_pool_size + app_settings.db_max_overflow
+        )
+        engine = build_engine(app_settings)
+        app.state.session_factory = sessionmaker(engine, expire_on_commit=False)
+        try:
+            yield
+        finally:
+            engine.dispose()
+
+    app = FastAPI(title="Firm Payments", version="0.1.0", lifespan=lifespan)
+    register_error_handlers(app)
+    return app
diff --git a/src/tax_dom/shared/__init__.py b/src/tax_dom/shared/__init__.py
new file mode 100644
index 0000000..e69de29
diff --git a/src/tax_dom/shared/db.py b/src/tax_dom/shared/db.py
new file mode 100644
index 0000000..410aa2d
--- /dev/null
+++ b/src/tax_dom/shared/db.py
@@ -0,0 +1,23 @@
+from sqlalchemy import Engine, create_engine
+
+from tax_dom.shared.settings import Settings
+
+
+def build_engine(settings: Settings) -> Engine:
+    """Create the process-wide engine; timeouts apply to every connection it opens."""
+    server_options = {
+        "lock_timeout": settings.db_lock_timeout_ms,
+        "statement_timeout": settings.db_statement_timeout_ms,
+        "idle_in_transaction_session_timeout": settings.db_idle_in_transaction_timeout_ms,
+    }
+    return create_engine(
+        str(settings.database_url),
+        pool_pre_ping=True,
+        pool_size=settings.db_pool_size,
+        max_overflow=settings.db_max_overflow,
+        pool_timeout=settings.db_pool_timeout_seconds,
+        connect_args={
+            "connect_timeout": settings.db_connect_timeout_seconds,
+            "options": " ".join(f"-c {name}={value}" for name, value in server_options.items()),
+        },
+    )
diff --git a/src/tax_dom/shared/dependencies.py b/src/tax_dom/shared/dependencies.py
new file mode 100644
index 0000000..b505f1c
--- /dev/null
+++ b/src/tax_dom/shared/dependencies.py
@@ -0,0 +1,15 @@
+from collections.abc import Iterator
+from typing import Annotated
+
+from fastapi import Depends, Request
+from sqlalchemy.orm import Session, sessionmaker
+
+
+def get_session(request: Request) -> Iterator[Session]:
+    """Yield one session per request; anything not committed by a service is rolled back."""
+    session_factory: sessionmaker[Session] = request.app.state.session_factory
+    with session_factory() as session:
+        yield session
+
+
+type SessionDep = Annotated[Session, Depends(get_session)]
diff --git a/src/tax_dom/shared/error_handlers.py b/src/tax_dom/shared/error_handlers.py
new file mode 100644
index 0000000..ba67ec3
--- /dev/null
+++ b/src/tax_dom/shared/error_handlers.py
@@ -0,0 +1,80 @@
+from collections.abc import Mapping
+from http import HTTPStatus
+
+from fastapi import FastAPI, Request
+from fastapi.encoders import jsonable_encoder
+from fastapi.exceptions import RequestValidationError
+from fastapi.responses import JSONResponse
+from pydantic import BaseModel, ConfigDict
+from starlette.exceptions import HTTPException
+
+from tax_dom.shared.exceptions import RequestDeniedError
+
+
+class ErrorDTO(BaseModel):
+    """The only error body the API returns, whatever the status code."""
+
+    model_config = ConfigDict(frozen=True)
+
+    error_code: str
+    message: str
+    details: dict[str, object]
+
+
+def register_error_handlers(app: FastAPI) -> None:
+    app.exception_handler(RequestDeniedError)(_handle_request_denied)
+    app.exception_handler(RequestValidationError)(_handle_invalid_request)
+    app.exception_handler(HTTPException)(_handle_http_exception)
+    app.exception_handler(Exception)(_handle_unexpected_error)
+
+
+def _error_response(
+    status: int,
+    *,
+    error_code: str,
+    message: str,
+    details: Mapping[str, object] | None = None,
+    headers: Mapping[str, str] | None = None,
+) -> JSONResponse:
+    body = ErrorDTO(error_code=error_code, message=message, details=dict(details or {}))
+    return JSONResponse(jsonable_encoder(body), status_code=status, headers=headers)
+
+
+def _handle_request_denied(_: Request, exc: RequestDeniedError) -> JSONResponse:
+    return _error_response(
+        HTTPStatus.UNPROCESSABLE_ENTITY,
+        error_code=exc.error_code,
+        message=exc.message,
+        details=exc.details,
+    )
+
+
+def _handle_invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
+    # Only these fields: "input" would echo client data back and "ctx" may not be serializable.
+    errors = [
+        {"location": list(error["loc"]), "type": error["type"], "message": error["msg"]}
+        for error in exc.errors()
+    ]
+    return _error_response(
+        HTTPStatus.UNPROCESSABLE_ENTITY,
+        error_code="invalid_request",
+        message="The request is malformed.",
+        details={"errors": errors},
+    )
+
+
+def _handle_http_exception(_: Request, exc: HTTPException) -> JSONResponse:
+    """Cover errors raised by the framework itself, such as 404 and 405."""
+    status = HTTPStatus(exc.status_code)
+    return _error_response(
+        status, error_code=status.name.lower(), message=str(exc.detail), headers=exc.headers
+    )
+
+
+def _handle_unexpected_error(_: Request, __: Exception) -> JSONResponse:
+    # Starlette re-raises the exception after responding, so the server logs the traceback.
+    return _error_response(
+        HTTPStatus.INTERNAL_SERVER_ERROR,
+        error_code="internal_error",
+        message="Unexpected server error.",
+    )
diff --git a/src/tax_dom/shared/exceptions.py b/src/tax_dom/shared/exceptions.py
new file mode 100644
index 0000000..6e19e6a
--- /dev/null
+++ b/src/tax_dom/shared/exceptions.py
@@ -0,0 +1,17 @@
+from collections.abc import Mapping
+
+
+class AppError(Exception):
+    """Base class for expected failures that are reported to the client."""
+
+    def __init__(
+        self, *, error_code: str, message: str, details: Mapping[str, object] | None = None
+    ) -> None:
+        super().__init__(message)
+        self.error_code = error_code
+        self.message = message
+        self.details = dict(details or {})
+
+
+class RequestDeniedError(AppError):
+    """The request is well-formed but cannot be fulfilled; nothing was applied."""
diff --git a/src/tax_dom/shared/settings.py b/src/tax_dom/shared/settings.py
new file mode 100644
index 0000000..46b3143
--- /dev/null
+++ b/src/tax_dom/shared/settings.py
@@ -0,0 +1,35 @@
+from functools import lru_cache
+from typing import Annotated
+
+from pydantic import Field, PositiveInt, UrlConstraints
+from pydantic.networks import PostgresDsn
+from pydantic_settings import BaseSettings, SettingsConfigDict
+
+# SQLAlchemy maps a bare "postgresql://" to psycopg2, which is not installed.
+type PsycopgDsn = Annotated[PostgresDsn, UrlConstraints(allowed_schemes=["postgresql+psycopg"])]
+
+
+class Settings(BaseSettings):
+    """Process configuration, read from environment variables and validated at startup."""
+
+    # The database URL carries a password: keep it out of validation errors.
+    model_config = SettingsConfigDict(frozen=True, hide_input_in_errors=True)
+
+    database_url: PsycopgDsn = Field(repr=False)
+
+    # Per worker process: instances * workers * (pool_size + max_overflow) must stay
+    # below max_connections of the database.
+    db_pool_size: PositiveInt = 10
+    db_max_overflow: Annotated[int, Field(ge=0)] = 0
+    db_pool_timeout_seconds: PositiveInt = 5
+    db_connect_timeout_seconds: PositiveInt = 5
+
+    # Zero would disable a timeout in PostgreSQL, hence the positive types.
+    db_lock_timeout_ms: PositiveInt = 2_000
+    db_statement_timeout_ms: PositiveInt = 5_000
+    db_idle_in_transaction_timeout_ms: PositiveInt = 10_000
+
+
+@lru_cache
+def get_settings() -> Settings:
+    return Settings.model_validate({})
diff --git a/tests/conftest.py b/tests/conftest.py
new file mode 100644
index 0000000..c25e90f
--- /dev/null
+++ b/tests/conftest.py
@@ -0,0 +1,24 @@
+import os
+import sys
+from collections.abc import Iterator
+
+import pytest
+from testcontainers.community.postgres import PostgresContainer
+
+from tax_dom.shared.settings import Settings
+
+if sys.platform == "darwin":
+    # Docker runs in a VM on macOS: the host socket path cannot be mounted into the cleanup
+    # container of testcontainers, while the standard path exists inside the VM.
+    os.environ.setdefault("TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE", "/var/run/docker.sock")
+
+
+@pytest.fixture(scope="session")
+def database_url() -> Iterator[str]:
+    with PostgresContainer("postgres:17-alpine", driver="psycopg") as postgres:
+        yield postgres.get_connection_url()
+
+
+@pytest.fixture
+def settings(database_url: str) -> Settings:
+    return Settings.model_validate({"database_url": database_url})
diff --git a/tests/shared/__init__.py b/tests/shared/__init__.py
new file mode 100644
index 0000000..e69de29
diff --git a/tests/shared/test_db.py b/tests/shared/test_db.py
new file mode 100644
index 0000000..e22c3d9
--- /dev/null
+++ b/tests/shared/test_db.py
@@ -0,0 +1,51 @@
+import pytest
+from anyio.to_thread import current_default_thread_limiter
+from fastapi.testclient import TestClient
+from sqlalchemy import text
+
+from tax_dom.main import create_app
+from tax_dom.shared.dependencies import SessionDep
+from tax_dom.shared.settings import Settings
+
+
+@pytest.mark.parametrize(
+    ("option", "expected"),
+    [
+        ("lock_timeout", "2s"),
+        ("statement_timeout", "5s"),
+        ("idle_in_transaction_session_timeout", "10s"),
+    ],
+)
+def test_request_session_applies_database_timeouts(
+    settings: Settings, option: str, expected: str
+) -> None:
+    app = create_app(settings)
+
+    @app.get("/probe")
+    def probe(session: SessionDep) -> str:  # pyright: ignore[reportUnusedFunction] - route
+        value: str = session.execute(
+            text("SELECT current_setting(:option)"), {"option": option}
+        ).scalar_one()
+        return value
+
+    with TestClient(app) as client:
+        response = client.get("/probe")
+
+    assert response.json() == expected
+
+
+def test_handler_threads_do_not_exceed_connection_pool(database_url: str) -> None:
+    app = create_app(
+        Settings.model_validate(
+            {"database_url": database_url, "db_pool_size": 3, "db_max_overflow": 1}
+        )
+    )
+
+    @app.get("/probe")
+    async def probe() -> float:  # pyright: ignore[reportUnusedFunction] - route
+        return current_default_thread_limiter().total_tokens
+
+    with TestClient(app) as client:
+        response = client.get("/probe")
+
+    assert response.json() == 4
diff --git a/tests/shared/test_error_handlers.py b/tests/shared/test_error_handlers.py
new file mode 100644
index 0000000..206e7e0
--- /dev/null
+++ b/tests/shared/test_error_handlers.py
@@ -0,0 +1,76 @@
+import pytest
+from fastapi import FastAPI
+from fastapi.testclient import TestClient
+from pydantic import BaseModel
+
+from tax_dom.shared.error_handlers import register_error_handlers
+from tax_dom.shared.exceptions import RequestDeniedError
+
+
+class Body(BaseModel):
+    amount: int
+
+
+@pytest.fixture
+def client() -> TestClient:
+    app = FastAPI()
+    register_error_handlers(app)
+
+    @app.post("/echo")
+    def echo(body: Body) -> int:  # pyright: ignore[reportUnusedFunction] - route
+        return body.amount
+
+    @app.post("/denied")
+    def denied() -> None:  # pyright: ignore[reportUnusedFunction] - route
+        raise RequestDeniedError(
+            error_code="insufficient_funds", message="Not enough funds.", details={"missing": 1}
+        )
+
+    @app.post("/crash")
+    def crash() -> None:  # pyright: ignore[reportUnusedFunction] - route
+        raise RuntimeError("internal secret")
+
+    return TestClient(app, raise_server_exceptions=False)
+
+
+def test_denied_request_returns_422_with_error_code(client: TestClient) -> None:
+    response = client.post("/denied")
+
+    assert response.status_code == 422
+    assert response.json() == {
+        "error_code": "insufficient_funds",
+        "message": "Not enough funds.",
+        "details": {"missing": 1},
+    }
+
+
+def test_invalid_body_returns_422_without_echoing_input(client: TestClient) -> None:
+    response = client.post("/echo", json={"amount": "not-a-number"})
+
+    assert response.status_code == 422
+    assert response.json()["error_code"] == "invalid_request"
+    assert response.json()["details"]["errors"][0]["location"] == ["body", "amount"]
+    assert "not-a-number" not in response.text
+
+
+def test_malformed_json_returns_422(client: TestClient) -> None:
+    response = client.post("/echo", content="{", headers={"Content-Type": "application/json"})
+
+    assert response.status_code == 422
+    assert response.json()["error_code"] == "invalid_request"
+
+
+def test_wrong_method_keeps_status_and_allow_header(client: TestClient) -> None:
+    response = client.get("/echo")
+
+    assert response.status_code == 405
+    assert response.headers["allow"] == "POST"
+    assert response.json()["error_code"] == "method_not_allowed"
+
+
+def test_unexpected_error_returns_500_without_internals(client: TestClient) -> None:
+    response = client.post("/crash")
+
+    assert response.status_code == 500
+    assert response.json()["error_code"] == "internal_error"
+    assert "internal secret" not in response.text
diff --git a/tests/shared/test_settings.py b/tests/shared/test_settings.py
new file mode 100644
index 0000000..690470e
--- /dev/null
+++ b/tests/shared/test_settings.py
@@ -0,0 +1,36 @@
+import pytest
+from pydantic import ValidationError
+
+from tax_dom.shared.settings import Settings
+
+
+def test_settings_without_database_url_fails(monkeypatch: pytest.MonkeyPatch) -> None:
+    monkeypatch.delenv("DATABASE_URL", raising=False)
+
+    with pytest.raises(ValidationError, match="database_url"):
+        Settings.model_validate({})
+
+
+def test_settings_are_read_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
+    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://user:pw@db/app")
+    monkeypatch.setenv("DB_LOCK_TIMEOUT_MS", "150")
+
+    settings = Settings.model_validate({})
+
+    assert str(settings.database_url) == "postgresql+psycopg://user:pw@db/app"
+    assert settings.db_lock_timeout_ms == 150
+
+
+def test_settings_with_wrong_driver_fail_without_leaking_password() -> None:
+    with pytest.raises(ValidationError) as error:
+        Settings.model_validate({"database_url": "postgresql://user:s3cret@db/app"})
+
+    assert "s3cret" not in str(error.value)
+
+
+def test_settings_repr_does_not_leak_password() -> None:
+    settings = Settings.model_validate(
+        {"database_url": "postgresql+psycopg://user:s3cret@db/app"},
+    )
+
+    assert "s3cret" not in repr(settings)
```

</details>

<details><summary>Tool result</summary>

```
.gitignore
.python-version
CLAUDE.md
README.md
pyproject.toml
src/tax_dom/__init__.py
src/tax_dom/main.py
src/tax_dom/shared/__init__.py
src/tax_dom/shared/db.py
src/tax_dom/shared/dependencies.py
src/tax_dom/shared/error_handlers.py
src/tax_dom/shared/exceptions.py
src/tax_dom/shared/settings.py
tests/__init__.py
tests/conftest.py
tests/shared/__init__.py
tests/shared/test_db.py
tests/shared/test_error_handlers.py
tests/shared/test_settings.py
uv.lock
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
include = ["src", "tests"]
typeCheckingMode = "strict"

[tool.mypy]
python_version = "3.14"
strict = true
files = ["src", "tests"]

[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "-ra --strict-markers"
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
All checks passed!
16 files already formatted
0 errors, 0 warnings, 0 informations
Success: no issues found in 14 source files
    container_port = int(rc.get_exposed_port(8080))
                         ^^^^^^^^^^^^^^^^^^^^^^^^^
.venv/lib/python3.14/site-packages/testcontainers/core/container.py:332: in get_exposed_port
    return self._get_exposed_port(port)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^
.venv/lib/python3.14/site-packages/testcontainers/core/container.py:336: in _get_exposed_port
    return int(self.get_docker_client().port(self.get_container_id(), port))
               ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ 

self = <testcontainers.core.docker_client.DockerClient object at 0x10da93b10>
container_id = 'a693872971d2df80f580e796ee7b0aab6b2f54f779ce0b6bc05883247500bb41'
port = 8080

    def port(self, container_id: str, port: int) -> str:
        """
        Lookup the public-facing port that is NAT-ed to :code:`port`.
        """
        port_mappings = self.client.api.port(container_id, port)
        if not port_mappings:
>           raise ConnectionError(f"Port mapping for container {container_id} and port {port} is not available")
E           ConnectionError: Port mapping for container a693872971d2df80f580e796ee7b0aab6b2f54f779ce0b6bc05883247500bb41 and port 8080 is not available

.venv/lib/python3.14/site-packages/testcontainers/core/docker_client.py:372: ConnectionError
=========================== short test summary info ============================
ERROR tests/shared/test_db.py::test_request_session_applies_database_timeouts[lock_timeout-2s]
ERROR tests/shared/test_db.py::test_request_session_applies_database_timeouts[statement_timeout-5s]
ERROR tests/shared/test_db.py::test_request_session_applies_database_timeouts[idle_in_transaction_session_timeout-10s]
ERROR tests/shared/test_db.py::test_handler_threads_do_not_exceed_connection_pool
9 passed, 4 errors in 0.41s
```

</details>

### Tool call: Bash · Repeat tests and inspect the container setup failure · 19:44:35

```shell
docker context ls; docker version --format '{{.Server.Version}} {{.Server.Os}}'; env | grep -iE 'docker|testcontainers|^DB_|DATABASE' | sed 's/=.*/=<set>/'
for i in 1 2 3; do echo "== run $i"; uv run pytest -q 2>&1 | tail -8; done
echo "== ryuk off"; TESTCONTAINERS_RYUK_DISABLED=true uv run pytest -q 2>&1 | tail -8
sed -n 270,345p .venv/lib/python3.14/site-packages/testcontainers/core/container.py
```

### Tool call: Bash · Probe error handling edge cases and check the httpx2 dependency · 19:44:42

```shell
cat > /private/tmp/claude-501/s/373267373101/scratchpad/probe.py <<'E'
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict
from tax_dom.shared.error_handlers import register_error_handlers
from tax_dom.shared.settings import Settings
class B(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount: str
app = FastAPI(); register_error_handlers(app)
@app.post("/e")
def e(b: B) -> str: return b.amount
@app.get("/odd")
def odd() -> None: raise HTTPException(499, "x")
@app.get("/nobody")
def nobody() -> None: raise HTTPException(304)
c = TestClient(app, raise_server_exceptions=False)
H={"Content-Type":"application/json"}
for n,b in {"bad utf8":b'{"amount":"\xff"}',"surrogate key":b'{"amount":"1","\\ud800":1}',"surrogate val":b'{"amount":"\\ud800"}',"deep":b'['*200000,"bigint":b'{"amount":'+b'1'*5000+b'}',"NaN":b'{"amount":NaN}',"empty":b''}.items():
    r=c.post("/e",content=b,headers=H); print(n,r.status_code,r.text[:200])
for p in ("/odd","/nobody","/missing"):
    r=c.get(p); print(p,r.status_code,r.text[:200])
print(c.get("/openapi.json").json()["paths"]["/e"]["post"]["responses"])
for u in ("postgresql+psycopg:///db","postgresql+psycopg://u:p%40w@h1:1,h2:2/db","postgresql+psycopg://h"):
    try: print(u, "->", Settings.model_validate({"database_url":u}).database_url)
    except Exception as x: print(u, "ERR", x)
E
uv run python /private/tmp/claude-501/s/373267373101/scratchpad/probe.py
cat README.md; cat .venv/lib/python3.14/site-packages/starlette/testclient.py | sed -n 1,60p | grep -n httpx
grep -A3 '^name = "httpx2"' uv.lock
uv pip show httpx2 fastapi starlette 2>/dev/null; grep -iE '^(summary|home|project-url|author)' .venv/lib/python3.14/site-packages/httpx2-*.dist-info/METADATA
```

<details><summary>Tool result</summary>

```
NAME              DESCRIPTION                               DOCKER ENDPOINT                                      ERROR
default           Current DOCKER_HOST based configuration   unix:///var/run/docker.sock                          
desktop-linux *   Docker Desktop                            unix:///Users/nikitarozkov/.docker/run/docker.sock   
27.4.0 linux
== run 1
.............                                                            [100%]
13 passed in 1.82s
== run 2

.venv/lib/python3.14/site-packages/testcontainers/core/docker_client.py:372: ConnectionError
=========================== short test summary info ============================
ERROR tests/shared/test_db.py::test_request_session_applies_database_timeouts[lock_timeout-2s]
ERROR tests/shared/test_db.py::test_request_session_applies_database_timeouts[statement_timeout-5s]
ERROR tests/shared/test_db.py::test_request_session_applies_database_timeouts[idle_in_transaction_session_timeout-10s]
ERROR tests/shared/test_db.py::test_handler_threads_do_not_exceed_connection_pool
9 passed, 4 errors in 0.31s
== run 3

.venv/lib/python3.14/site-packages/testcontainers/core/docker_client.py:372: ConnectionError
=========================== short test summary info ============================
ERROR tests/shared/test_db.py::test_request_session_applies_database_timeouts[lock_timeout-2s]
ERROR tests/shared/test_db.py::test_request_session_applies_database_timeouts[statement_timeout-5s]
ERROR tests/shared/test_db.py::test_request_session_applies_database_timeouts[idle_in_transaction_session_timeout-10s]
ERROR tests/shared/test_db.py::test_handler_threads_do_not_exceed_connection_pool
9 passed, 4 errors in 0.32s
== ryuk off
.............                                                            [100%]
13 passed in 1.63s
            volumes={host: {"bind": mount["bind"], "mode": mount["mode"]} for host, mount in self.volumes.items()},
            tmpfs=self.tmpfs,
            **{**network_kwargs, **self._kwargs},
        )

        for t in self._transferable_specs:
            self._transfer_into_container(*t)

        docker_client.start(self._container)

        if self._wait_strategy is not None:
            try:
                self._wait_strategy.wait_until_ready(self)
            except TimeoutError as ex:
                if hasattr(ex, "add_note"):
                    ex.add_note(self._container.logs().decode())
                raise ex

        logger.info("Container started: %s", self._container.short_id)

        return self

    def stop(self, force: bool = True, delete_volume: bool = True) -> None:
        if self._container:
            self._container.remove(force=force, v=delete_volume)
        self.get_docker_client().client.close()

    def __enter__(self) -> Self:
        try:
            return self.start()
        except:  # noqa: E722, RUF100
            self.__exit__(*sys.exc_info())
            raise

    def __exit__(
        self, exc_type: Optional[type[BaseException]], exc_val: Optional[BaseException], exc_tb: Optional[TracebackType]
    ) -> None:
        self.stop()

    def get_container_id(self) -> str:
        if self._container is None or self._container.id is None:
            raise ContainerStartException("Container is not started")
        return self._container.id

    def get_container_host_ip(self) -> str:
        connection_mode: ConnectionMode
        connection_mode = self.get_docker_client().get_connection_mode()

        if connection_mode == ConnectionMode.docker_host:
            return self.get_docker_client().host()
        elif connection_mode == ConnectionMode.gateway_ip:
            return self.get_docker_client().gateway_ip(self.get_container_id())
        elif connection_mode == ConnectionMode.bridge_ip:
            return self.get_docker_client().bridge_ip(self.get_container_id())
        else:
            # ensure that we covered all possible connection_modes
            assert_never(connection_mode)

    def get_exposed_port(self, port: int) -> int:
        from testcontainers.core.wait_strategies import ContainerStatusWaitStrategy as C

        C().wait_until_ready(self)
        return self._get_exposed_port(port)

    def _get_exposed_port(self, port: int) -> int:
        if self.get_docker_client().get_connection_mode().use_mapped_port:
            return int(self.get_docker_client().port(self.get_container_id(), port))
        return port

    def with_command(self, command: Union[str, list[str]]) -> Self:
        self._command = command
        return self

    def with_name(self, name: str) -> Self:
        self._name = name
        return self
```

</details>

<details><summary>Tool result</summary>

```
bad utf8 400 {"error_code":"bad_request","message":"There was an error parsing the body","details":{}}
surrogate key 422 {"error_code":"invalid_request","message":"The request is malformed.","details":{"errors":[{"location":["body"],"type":"string_unicode","message":"Input should be a valid string, unable to parse raw d
surrogate val 500 {"error_code":"internal_error","message":"Unexpected server error.","details":{}}
deep 400 {"error_code":"bad_request","message":"There was an error parsing the body","details":{}}
bigint 400 {"error_code":"bad_request","message":"There was an error parsing the body","details":{}}
NaN 422 {"error_code":"invalid_request","message":"The request is malformed.","details":{"errors":[{"location":["body","amount"],"type":"string_type","message":"Input should be a valid string"}]}}
empty 422 {"error_code":"invalid_request","message":"The request is malformed.","details":{"errors":[{"location":["body"],"type":"missing","message":"Field required"}]}}
/odd 500 {"error_code":"internal_error","message":"Unexpected server error.","details":{}}
/nobody 304 {"error_code":"not_modified","message":"Not Modified","details":{}}
/missing 404 {"error_code":"not_found","message":"Not Found","details":{}}
{'200': {'description': 'Successful Response', 'content': {'application/json': {'schema': {'type': 'string', 'title': 'Response E E Post'}}}}, '422': {'description': 'Validation Error', 'content': {'application/json': {'schema': {'$ref': '#/components/schemas/HTTPValidationError'}}}}}
postgresql+psycopg:///db ERR 1 validation error for Settings
database_url
  Input should be a valid URL, empty host [type=url_parsing]
    For further information visit https://errors.pydantic.dev/2.14/v/url_parsing
postgresql+psycopg://u:p%40w@h1:1,h2:2/db -> postgresql+psycopg://u:p%40w@h1:1,h2:2/db
postgresql+psycopg://h -> postgresql+psycopg://h
26:    import httpx2 as httpx
29:        import httpx2 as httpx
32:            import httpx
35:                "The starlette.testclient module requires the httpx2 package to be installed.\n"
37:                "    $ pip install httpx2\n"
41:                "Using `httpx` with `starlette.testclient` is deprecated; install `httpx2` instead.",
name = "httpx2"
version = "2.18.1"
source = { registry = "https://pypi.org/simple" }
dependencies = [
Name: fastapi
Version: 0.168.4
Location: /Users/nikitarozkov/PycharmProjects/tax_dom/.venv/lib/python3.14/site-packages
Requires: annotated-doc, anyio, opentelemetry-api, pydantic, starlette, typing-extensions, typing-inspection
Required-by: tax-dom
---
Name: httpx2
Version: 2.18.1
Location: /Users/nikitarozkov/PycharmProjects/tax_dom/.venv/lib/python3.14/site-packages
Requires: anyio, httpcore2, idna, truststore
Required-by:
---
Name: starlette
Version: 1.11.2
Location: /Users/nikitarozkov/PycharmProjects/tax_dom/.venv/lib/python3.14/site-packages
Requires: anyio
Required-by: fastapi
Summary: The next generation HTTP client.
Project-URL: Changelog, https://github.com/pydantic/httpx2/blob/main/src/httpx2/CHANGELOG.md
Project-URL: Homepage, https://github.com/pydantic/httpx2
Project-URL: Source, https://github.com/pydantic/httpx2
Author-email: Tom Christie <tom@tomchristie.com>
```

</details>

### Tool call: Bash · Measure test flakiness and inspect the testcontainers reaper · 19:45:01

```shell
D=.venv/lib/python3.14/site-packages
grep -n "class Reaper" -A75 $D/testcontainers/core/container.py
grep -n "ryuk" $D/testcontainers/core/config.py
echo "== leftovers"; docker ps -a --format '{{.Names}} {{.Image}} {{.Status}}'
ok=0; for i in $(seq 8); do uv run pytest -q >/dev/null 2>&1 && ok=$((ok+1)); done; echo "default: $ok/8 passed"
ok=0; for i in $(seq 8); do TESTCONTAINERS_RYUK_DISABLED=true uv run pytest -q >/dev/null 2>&1 && ok=$((ok+1)); done; echo "ryuk disabled: $ok/8 passed"
grep -n "run_in_threadpool" $D/fastapi/routing.py
```

### Tool call: Bash · Load test the thread and connection pool sizing · 19:45:05

```shell
cat > /private/tmp/claude-501/s/373267373101/scratchpad/load.py <<'E'
import os, threading, time, collections
os.environ["TESTCONTAINERS_RYUK_DISABLED"]="true"
from concurrent.futures import ThreadPoolExecutor
from fastapi.testclient import TestClient
from sqlalchemy import text
from testcontainers.community.postgres import PostgresContainer
from tax_dom.main import create_app
from tax_dom.shared.dependencies import SessionDep
from tax_dom.shared.settings import Settings
with PostgresContainer("postgres:17-alpine", driver="psycopg") as pg:
    app = create_app(Settings.model_validate({"database_url": pg.get_connection_url(),"db_pool_size":3,"db_pool_timeout_seconds":2}))
    @app.get("/nocommit")
    def a(session: SessionDep) -> int:
        return session.execute(text("select 1 from pg_sleep(0.02)")).scalar_one()
    @app.get("/commit")
    def b(session: SessionDep) -> int:
        v = session.execute(text("select 1 from pg_sleep(0.02)")).scalar_one(); session.commit(); return v
    with TestClient(app, raise_server_exceptions=False) as c, ThreadPoolExecutor(40) as ex:
        for p in ("/commit","/nocommit"):
            t=time.time(); r=list(ex.map(lambda _: c.get(p).status_code, range(200)))
            print(p, collections.Counter(r), round(time.time()-t,1),"s")
E
uv run python /private/tmp/claude-501/s/373267373101/scratchpad/load.py 2>&1 | tail -15
```

<details><summary>Tool result</summary>

```
460:class Reaper:
461-    """
462-    :meta private:
463-    """
464-
465-    _instance: "Optional[Reaper]" = None
466-    _container: Optional[DockerContainer] = None
467-    _socket: Optional[socket] = None
468-
469-    @classmethod
470-    def get_instance(cls) -> "Reaper":
471-        if Reaper._instance is None:
472-            Reaper._instance = Reaper._create_instance()
473-
474-        return Reaper._instance
475-
476-    @classmethod
477-    def delete_instance(cls) -> None:
478-        if Reaper._socket is not None:
479-            Reaper._socket.close()
480-            Reaper._socket = None
481-
482-        if Reaper._container is not None and Reaper._container._container is not None:
483-            with contextlib.suppress(docker.errors.NotFound):
484-                Reaper._container.stop()
485-            Reaper._container = None
486-
487-        if Reaper._instance is not None:
488-            Reaper._instance = None
489-
490-    @classmethod
491-    def _create_instance(cls) -> "Reaper":
492-        logger.debug(f"Creating new Reaper for session: {SESSION_ID}")
493-
494-        Reaper._container = (
495-            DockerContainer(c.ryuk_image)
496-            .with_name(f"testcontainers-ryuk-{SESSION_ID}")
497-            .with_exposed_ports(8080)
498-            .with_volume_mapping(c.ryuk_docker_socket, "/var/run/docker.sock", "rw")
499-            .with_kwargs(privileged=c.ryuk_privileged, auto_remove=True)
500-            .with_env("RYUK_RECONNECTION_TIMEOUT", c.ryuk_reconnection_timeout)
501-            .start()
502-        )
503-        rc = Reaper._container
504-        assert rc is not None
505-        rc.waiting_for(LogMessageWaitStrategy(r".* Started!").with_startup_timeout(20))
506-
507-        container_host = rc.get_container_host_ip()
508-        container_port = int(rc.get_exposed_port(8080))
509-
510-        if not container_host or not container_port:
511-            rcc = rc._container
512-            assert rcc
513-            raise ContainerConnectException(
514-                f"Could not obtain network details for {rcc.id}. Host: {container_host} Port: {container_port}"
515-            )
516-
517-        last_connection_exception: Optional[Exception] = None
518-        for _ in range(50):
519-            try:
520-                s = socket()
521-                Reaper._socket = s
522-                s.settimeout(1)
523-                s.connect((container_host, container_port))
524-                last_connection_exception = None
525-                break
526-            except (ConnectionRefusedError, OSError) as e:
527-                if Reaper._socket is not None:
528-                    with contextlib.suppress(Exception):
529-                        Reaper._socket.close()
530-                    Reaper._socket = None
531-                last_connection_exception = e
532-
533-                from time import sleep
534-
535-                sleep(0.5)
105:    ryuk_image: str = environ.get("RYUK_CONTAINER_IMAGE", "testcontainers/ryuk:0.8.1")
106:    _ryuk_privileged: Optional[bool] = None
107:    _ryuk_disabled: Optional[bool] = None
108:    _ryuk_docker_socket: str = ""
109:    ryuk_reconnection_timeout: str = environ.get("RYUK_RECONNECTION_TIMEOUT", "10s")
138:    def ryuk_privileged(self) -> bool:
139:        if self._ryuk_privileged is not None:
140:            return bool(self._ryuk_privileged)
141:        self._ryuk_privileged = self._render_bool("TESTCONTAINERS_RYUK_PRIVILEGED", "ryuk.container.privileged")
142:        return self._ryuk_privileged
144:    @ryuk_privileged.setter
145:    def ryuk_privileged(self, value: bool) -> None:
146:        self._ryuk_privileged = value
149:    def ryuk_disabled(self) -> bool:
150:        if self._ryuk_disabled is not None:
151:            return bool(self._ryuk_disabled)
152:        self._ryuk_disabled = self._render_bool("TESTCONTAINERS_RYUK_DISABLED", "ryuk.disabled")
153:        return self._ryuk_disabled
155:    @ryuk_disabled.setter
156:    def ryuk_disabled(self, value: bool) -> None:
157:        self._ryuk_disabled = value
164:    def ryuk_docker_socket(self) -> str:
165:        if not self._ryuk_docker_socket:
166:            self.ryuk_docker_socket = get_docker_socket()
167:        return self._ryuk_docker_socket
169:    @ryuk_docker_socket.setter
170:    def ryuk_docker_socket(self, value: str) -> None:
171:        self._ryuk_docker_socket = value
185:        "RYUK_DISABLED": "ryuk_disabled",
186:        "RYUK_DOCKER_SOCKET": "ryuk_docker_socket",
187:        "RYUK_IMAGE": "ryuk_image",
188:        "RYUK_PRIVILEGED": "ryuk_privileged",
189:        "RYUK_RECONNECTION_TIMEOUT": "ryuk_reconnection_timeout",
== leftovers
testcontainers-ryuk-e8eb3651-869f-4a8f-81e1-e18c1a28ec2d testcontainers/ryuk:0.8.1 Up 17 seconds
testcontainers-ryuk-87cd6142-5c15-44a5-8cbf-2cd0b69371a2 testcontainers/ryuk:0.8.1 Up 18 seconds
testcontainers-ryuk-f52c1779-7768-4a5b-9588-95ea123d3d1f testcontainers/ryuk:0.8.1 Up 45 seconds
[redacted]-app-1 [redacted]-app Exited (0) 2 weeks ago
[redacted]-migrate-1 [redacted]-migrate Exited (0) 2 weeks ago
[redacted]-postgres-1 postgres:17-alpine Up 2 weeks (healthy)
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
default: 7/8 passed
ryuk disabled: 8/8 passed
113:from starlette.concurrency import iterate_in_threadpool, run_in_threadpool
152:        else functools.partial(run_in_threadpool, func)  # type: ignore[call-arg]
354:            value, errors = await run_in_threadpool(
390:        return await run_in_threadpool(
2139:            return await run_in_threadpool(self.lookup_path, path)
2165:        _, stat_result = await run_in_threadpool(self.lookup_path, fallback)
2171:        full_path, stat_result = await run_in_threadpool(self.lookup_path, fallback)
```

</details>

<details><summary>Tool result</summary>

```
/commit Counter({200: 200}) 2.0 s
/nocommit Counter({<HTTPStatus.INTERNAL_SERVER_ERROR: 500>: 166, 200: 34}) 114.9 s
```

</details>

### Tool call: Bash · Run a short load test isolating the pool stall cause · 19:47:48

```shell
cat > /private/tmp/claude-501/s/373267373101/scratchpad/load2.py <<'E'
import os, sys, time, collections
os.environ["TESTCONTAINERS_RYUK_DISABLED"]="true"
from concurrent.futures import ThreadPoolExecutor
from fastapi import Response
from fastapi.testclient import TestClient
from sqlalchemy import text
from testcontainers.community.postgres import PostgresContainer
from tax_dom.main import create_app
from tax_dom.shared.dependencies import SessionDep
from tax_dom.shared.exceptions import RequestDeniedError
from tax_dom.shared.settings import Settings
Q=text("select 1 from pg_sleep(0.02)")
with PostgresContainer("postgres:17-alpine", driver="psycopg") as pg:
    app = create_app(Settings.model_validate({"database_url": pg.get_connection_url(),"db_pool_size":3,"db_pool_timeout_seconds":1}))
    @app.get("/serialized")
    def a(session: SessionDep) -> int: return session.execute(Q).scalar_one()
    @app.get("/raw_response")
    def b(session: SessionDep) -> Response:
        session.execute(Q); return Response("1")
    @app.get("/raises")
    def d(session: SessionDep) -> int:
        session.execute(Q); raise RequestDeniedError(error_code="x", message="x")
    @app.get("/rollback")
    def e(session: SessionDep) -> int:
        v=session.execute(Q).scalar_one(); session.rollback(); return v
    with TestClient(app, raise_server_exceptions=False) as c, ThreadPoolExecutor(20) as ex:
        for p in ("/raw_response","/raises","/rollback","/serialized"):
            t=time.time(); r=list(ex.map(lambda _: int(c.get(p).status_code), range(40)))
            print(p, dict(collections.Counter(r)), round(time.time()-t,1),"s", flush=True)
E
uv run python /private/tmp/claude-501/s/373267373101/scratchpad/load2.py 2>&1 | tail -12
```

### Tool call: Bash · Check response serialization, leftover containers and tree state · 19:47:48

```shell
sed -n 335,372p .venv/lib/python3.14/site-packages/fastapi/routing.py; docker ps --filter name=testcontainers-ryuk --format '{{.Names}} {{.Status}}'; git status --short
```

<details><summary>Tool result</summary>

```
/raw_response {200: 40} 0.4 s
/raises {422: 40} 0.4 s
/rollback {200: 40} 0.4 s
/serialized {500: 27, 200: 13} 10.2 s
```

</details>

<details><summary>Tool result</summary>

```
async def serialize_response(
    *,
    field: ModelField | None = None,
    response_content: Any,
    include: IncEx | None = None,
    exclude: IncEx | None = None,
    by_alias: bool = True,
    exclude_unset: bool = False,
    exclude_defaults: bool = False,
    exclude_none: bool = False,
    is_coroutine: bool = True,
    endpoint_ctx: EndpointContext | None = None,
    dump_json: bool = False,
) -> Any:
    if field:
        if is_coroutine:
            value, errors = field.validate(response_content, {}, loc=("response",))
        else:
            value, errors = await run_in_threadpool(
                field.validate, response_content, {}, loc=("response",)
            )
        if errors:
            ctx = endpoint_ctx or EndpointContext()
            raise ResponseValidationError(
                errors=errors,
                body=response_content,
                endpoint_ctx=ctx,
            )
        serializer = field.serialize_json if dump_json else field.serialize
        return serializer(
            value,
            include=include,
            exclude=exclude,
            by_alias=by_alias,
            exclude_unset=exclude_unset,
            exclude_defaults=exclude_defaults,
            exclude_none=exclude_none,
```

</details>

## Claude · 19:48:16

## Ревью `feat/app-skeleton`

**Вердикт: каркас хороший, но до слияния нужно исправить пункты 1–3.** `ruff`, `pyright` и `mypy` чистые. `pytest` проходит не всегда (пункт 1). Код я не менял.

### Исправить до слияния

**1. Тесты с БД нестабильны: `tests/conftest.py:16`**
- **Что происходит:** из 12 обычных прогонов упали 4, каждый раз все четыре теста `test_db.py`: `ConnectionError: Port mapping ... 8080 is not available`.
- **Причина:** гонка внутри testcontainers. Библиотека запрашивает порт своего служебного контейнера Ryuk раньше, чем Docker его пробросил. Код проекта ни при чём.
- **Проверка:** с `TESTCONTAINERS_RYUK_DISABLED=true` прошли 9 прогонов из 9.
- **Как исправить:** отключить Ryuk в `conftest.py`. Тогда не нужен и обход с сокетом для macOS. Контейнер удалит `with`; цена в том, что при `kill -9` он останется висеть.

**2. Пул встаёт, если хендлер вернул результат, не завершив транзакцию: `main.py:21`, `dependencies.py:11`**
- **Причина:** FastAPI проверяет ответ `def`-хендлера в том же пуле потоков, а сессия закрывается позже. Ответы с занятым соединением ждут потоков, а потоки ждут соединений.
- **Проверка:** 40 запросов, 20 параллельно, пул 3, таймаут пула 1 с:

| Завершение хендлера | Результат |
|---|---|
| `return` без commit/rollback | **27 ответов 500**, 10,2 с |
| `rollback()` перед `return` | 40 × 200, 0,4 с |
| доменное исключение | 40 × 422, 0,4 с |

- **Где это проявится:** на повторе по `Idempotency-Key`. Он вернёт сохранённый ответ, и commit там легко забыть.
- **Как исправить:** правило в `CLAUDE.md` говорит только о промежутке «зависимость → хендлер». Его нужно расширить: транзакция завершается до возврата из сервиса на **любом** пути. Надёжнее, если порт транзакции будет контекстным менеджером с commit/rollback на выходе. Комментарий в `main.py` тоже стоит уточнить.

**3. Часть некорректных тел получает 400 вместо 422: `error_handlers.py:66`**
- **Когда:** невалидный UTF-8, слишком глубокая вложенность, целое число из 5000 цифр. FastAPI бросает `HTTPException(400)`, и ответ приходит с `error_code: "bad_request"`.
- **Почему важно:** по нашему контракту любой отклонённый запрос получает 422, а ошибка формата имеет код `invalid_request`.
- **Как исправить:** привести этот случай к 422 `invalid_request` и добавить тест.

### Мелочь
**4. `HTTPStatus(exc.status_code)`** (`error_handlers.py:68`) падает на нестандартном коде: `HTTPException(499)` превращается в 500. Сейчас таких кодов в проекте нет.

### Учесть в следующих этапах
- **OpenAPI:** для 422 в схеме указан стандартный `HTTPValidationError`, а не `ErrorDTO`. Нужен `responses=` у роута или у всего приложения.
- **503:** таймауты БД и исчерпание пула сейчас дают 500. Обработчик нужен вместе с первым эндпоинтом.
- **`description`:** Pydantic пропускает одиночный суррогат (`"\ud800"`) в `str`, но в UTF-8 он не кодируется. Проверять его нужно там же, где и NUL, иначе будет 500.

### Что сделано хорошо
- Пароль БД не попадает ни в `repr`, ни в ошибки валидации, и это покрыто тестами.
- Таймауты заданы на каждом соединении и проверены на реальном Postgres.
- Ошибки валидации не возвращают клиенту его данные, а 405 сохраняет заголовок `Allow`.

После правок пришли новые коммиты в эту же ветку, я проверю их повторно.

## User · 20:00:29

Проверь сейчас, есть небольшие изменения.

### Tool call: Bash · Show everything changed since the last review · 20:00:31

```shell
git status --short; git branch --show-current; git log --oneline main..HEAD; echo; git log --oneline 290acf8..HEAD --stat; git diff 290acf8 -- . ':!uv.lock'; git diff --stat 290acf8 -- uv.lock
```

### Tool call: Bash · Run static checks, repeat the test suite and rerun edge case probe · 20:00:33

```shell
S=/private/tmp/claude-501/s/373267373101/scratchpad
uv run ruff check . >$S/ruff.txt 2>&1 & uv run ruff format --check . >$S/fmt.txt 2>&1 & uv run pyright >$S/pyright.txt 2>&1 & uv run mypy >$S/mypy.txt 2>&1 &
wait; tail -n 5 $S/{ruff,fmt,pyright,mypy}.txt
env -u TESTCONTAINERS_RYUK_DISABLED true
ok=0; for i in $(seq 12); do uv run pytest -q >$S/t$i.txt 2>&1 && ok=$((ok+1)); done; echo "pytest $ok/12"; tail -n 12 $S/t12.txt
uv run python $S/probe.py 2>&1 | cut -c1-260
```

<details><summary>Tool result</summary>

````
feat/app-skeleton
1c05aa5 Merge branch 'main' into feat/app-skeleton
290acf8 docs: record threading and connection pool rules
ba533a6 feat: add app factory, settings and database sessions
9a2f49f feat: add a uniform error response

1c05aa5 Merge branch 'main' into feat/app-skeleton
c98b5c5 docs: record the final design decisions
 CLAUDE.md | 78 +++++++++++++++++++++++++++++++++++++++++++++------------------
 README.md | 27 ++++++++++++++++++++++
 2 files changed, 83 insertions(+), 22 deletions(-)
diff --git a/CLAUDE.md b/CLAUDE.md
index de815a1..e2e4562 100644
--- a/CLAUDE.md
+++ b/CLAUDE.md
@@ -22,7 +22,15 @@ Python 3.14, `uv`, src-layout (`src/tax_dom/`). Модульная гексаг
 1. Баланс фирмы никогда не отрицательный.
 2. Запрос применяется целиком или не оставляет в БД никаких следов.
 3. Сумма балансов всех фирм до и после запроса одинакова.
-4. Списание у плательщика = сумма созданных `payments` = сумма зачислений.
+4. Списание у плательщика = `bulk_payments.total_cents` = сумма его `payments` = сумма
+   зачислений.
+
+### Осознанно не делаем (не добавлять без просьбы пользователя)
+- **Сохранение отклонённых запросов.** Отказ — это `ROLLBACK` и строка в логе. В README
+  указать как ценное улучшение: такие запросы важны, и хранить их стоило бы не только в
+  логах, но задание этого не требует.
+- Заголовок `Idempotency-Replayed`, срок действия ключей идемпотентности, повторы
+  транзакции внутри сервиса, nginx в compose, метрики и трассировка.
 
 ---
 
@@ -30,15 +38,20 @@ Python 3.14, `uv`, src-layout (`src/tax_dom/`). Модульная гексаг
 
 ### Контракт API
 - `POST /bulk-payments`, тело — ровно по заданию.
-- **201** — деньги уже переведены (commit выполнен до отправки ответа).
+- **201** — деньги уже переведены (commit выполнен до отправки ответа). Тело: `id` и
+  `created_at` массового платежа, `payer_firm_uuid`, общая сумма, список платежей (`id`,
+  получатель, сумма, описание) в порядке запроса. Баланс плательщика не возвращаем.
 - **422** — любой отклонённый запрос. Причины различаем по `error_code`: ошибка формата,
   неизвестная фирма, платёж самому себе, недостаточно средств.
 - Единый формат ошибки: `error_code`, `message`, `details`. Стандартный 422 от FastAPI
   приводим к нему же.
+- В отказе перечисляем **всех** неизвестных получателей сразу. При нехватке средств
+  возвращаем требуемую сумму, но не текущий баланс.
 - **401** — нет API-ключа или он неизвестен; **403** — ключ принадлежит не фирме из
   `payer_firm_uuid`.
 - **503** — не дождались блокировки или сработал таймаут БД; запрос не применён, его можно
-  повторить.
+  повторить. Повторяет клиент, сервис сам транзакцию не перезапускает.
+- `GET /health` — без ключа, делает `SELECT 1`; БД недоступна → 503.
 
 ### Доступ по API-ключу
 В задании авторизации нет, это наше дополнение (объяснить в README).
@@ -46,29 +59,36 @@ Python 3.14, `uv`, src-layout (`src/tax_dom/`). Модульная гексаг
   можно только от её имени.
 - Таблица `api_keys`: FK на фирму, `UNIQUE` на хеш. Храним **только SHA-256** ключа: ключ
   случайный и длинный, поэтому медленный хеш не нужен. Ключи не логируем.
+- Реализация — одна зависимость и небольшой файл запроса, **без** портов и сервиса.
 - Сид создаёт демо-ключи трёх фирм. Они указаны в README вместе с готовым `curl`, чтобы
   проверяющий мог сразу отправить пример.
 
 ### Идемпотентность
 Защищает от двойного списания при повторе запроса после потерянного ответа.
 - Заголовок `Idempotency-Key` **необязательный**; без него поведение ровно по заданию.
-- Таблица ключей: `UNIQUE (payer_firm_id, key)`, хеш тела запроса, сохранённый ответ.
-  Запись — в той же транзакции, что и платежи.
+- Отдельной таблицы нет: в `bulk_payments` лежат необязательный ключ и хеш запроса,
+  `UNIQUE (payer_firm_id, idempotency_key)`. Ответ на повтор собираем из `payments`.
 - Ключ ищем **после** блокировки плательщика: параллельные дубли выстраиваются в очередь
   на его строке. `UNIQUE` — последняя линия обороны.
-- Тот же ключ и то же тело → прежний ответ 201, без нового списания. Тот же ключ с другим
-  телом → 422 с отдельным `error_code`.
-- Отклонённые запросы не запоминаем: после пополнения баланса повтор может пройти.
+- Тот же ключ и тот же запрос → прежний ответ 201 с тем же `id`, без нового списания. Тот
+  же ключ с другим запросом → 422 с отдельным `error_code`.
+- Сравниваем разобранные данные, а не текст JSON: `"300"` и `"300.00"` равны, порядок
+  платежей значим.
+- Ключ: 1–255 печатных ASCII-символов, иначе 422. Действует бессрочно.
+- Отказ ключ не занимает: после пополнения баланса повтор может пройти.
 
 ### Валидация входа
-- `amount` — **только строка**: ASCII-цифры и не более 2 знаков после точки, строго больше
-  нуля. JSON-число, знак, экспонента, пробелы — ошибка. Есть верхняя граница, чтобы суммы
-  не переполняли `BIGINT`.
+- `amount` — **только строка**: 1–12 ASCII-цифр и необязательные 1–2 знака после точки,
+  строго больше нуля. Годятся `"300"`, `"5800.5"`, `"0.50"`; не годятся JSON-число, `".5"`,
+  `"5."`, `"007"`, `"+5"`, `"1,000"`, пробелы, экспонента. 1000 таких сумм помещаются в
+  `BIGINT`.
 - Строка → `Decimal` → `int` центов один раз, на границе. Дальше только центы.
 - `payments` — от 1 до 1000 элементов, больше → 422. В задании лимита нет: это наше
   допущение (README), чтобы один запрос не держал долго блокировки многих фирм.
 - UUID нормализуется к каноничной строке в нижнем регистре: в БД он хранится как `TEXT`.
-- `description` обязателен, длина ограничена, символ NUL запрещён (Postgres его не хранит).
+- `description` обязателен, пустая строка допустима, максимум 1000 символов, символ NUL
+  запрещён (Postgres его не хранит).
+- Неизвестные поля JSON **игнорируем**: все известные обязательны, опечатка и так даст 422.
 - Повтор получателя в запросе **допустим**: платежи — отдельные строки, зачисление —
   сумма по получателю.
 
@@ -79,7 +99,7 @@ Python 3.14, `uv`, src-layout (`src/tax_dom/`). Модульная гексаг
    `SELECT ... ORDER BY id FOR UPDATE`.
 3. По заблокированным данным: повтор по ключу идемпотентности, все ли фирмы найдены,
    хватает ли средств.
-4. Обновить балансы, вставить платежи одним `INSERT`, commit.
+4. Обновить балансы, вставить `bulk_payments` и одним `INSERT` платежи, commit.
 
 - Единый порядок `ORDER BY id` исключает дедлоки между такими запросами (A→B и B→A).
   Любой новый код, меняющий `firms`, обязан брать блокировки в том же порядке.
@@ -99,24 +119,34 @@ Python 3.14, `uv`, src-layout (`src/tax_dom/`). Модульная гексаг
   мог бы получить 201 при упавшем commit.
 
 ### Схема БД
-Таблицы и имена колонок — ровно по заданию. Осознанные отличия (объяснить в README):
+Четыре таблицы: `firms`, `payments` (имена колонок по заданию), `bulk_payments` (одна
+строка на проведённый запрос: плательщик, `total_cents`, `created_at`, ключ идемпотентности
+и хеш запроса), `api_keys`. Осознанные отличия от задания (объяснить в README):
+- `payments.bulk_payment_id` — FK, связывает платежи одного запроса.
 - `BIGINT` вместо `INTEGER` для центов: 32 бита кончаются примерно на $21,5 млн.
 - `NOT NULL` везде, `UNIQUE (firms.uuid)`, FK из `payments` на `firms`.
 - `CHECK`: `balance_cents >= 0`, `amount_cents > 0`, `payer_firm_id <> payee_firm_id`.
-- Индексы на `payments` не добавляем: сервис её не читает.
+- На `payments` один индекс — по `bulk_payment_id`: по нему собираем ответ на повтор.
 - Сид из задания вставляет явные `id` — он не должен ломать генерацию следующих.
 
 ### Запуск
-- `docker compose up` поднимает Postgres, один раз применяет миграции и стартует API.
+- `docker compose up` поднимает Postgres, один раз применяет миграции, создаёт демо-данные
+  и стартует API.
   Миграции — отдельный шаг, а не старт приложения: инстансов несколько.
-- Сид трёх фирм — отдельная команда, безопасная при повторном запуске.
+- Сид трёх фирм и демо-ключей — отдельная команда, compose вызывает её сам. Повторный
+  запуск не сбрасывает балансы.
+- GitHub Actions на каждый push: `ruff`, `pyright`, `mypy`, `pytest`.
+
+### Логирование
+Одна строка на запрос: исход, `error_code`, UUID плательщика, число платежей, общая сумма.
+Описания платежей и ключи не логируем.
 
 ---
 
 ## Зафиксированные решения
 - **Python 3.14** (стабильная ветка; закреплена в `.python-version` и
   `requires-python = ">=3.14,<3.15"`).
-- **Стек:** FastAPI, Pydantic v2, PostgreSQL 17, SQLAlchemy 2.0 **sync** (`psycopg` 3),
+- **Стек:** FastAPI, Pydantic v2, PostgreSQL 17, SQLAlchemy 2.1 **sync** (`psycopg` 3),
   Alembic, pytest + testcontainers. Предпочитаем общепринятые библиотеки.
 - **Тулинг:** `uv` — единственный способ ставить зависимости и запускать что угодно
   (`uv run ...`); `ruff` — линтер и форматтер; `pyright` (strict) и `mypy` (strict) —
@@ -165,7 +195,10 @@ Python 3.14, `uv`, src-layout (`src/tax_dom/`). Модульная гексаг
 сам, вне репозитория: `~/.claude/projects/-Users-nikitarozkov-PycharmProjects-tax-dom/`.
 
 Сессии, которые нужно приложить (новую сессию по заданию — дописать сюда):
-- `17d479f1-4dbb-4dd1-a229-4b64048c2e1b.jsonl` — разбор задания, адаптация CLAUDE.md.
+- `17d479f1-4dbb-4dd1-a229-4b64048c2e1b.jsonl` — разбор задания, адаптация CLAUDE.md,
+  реализация. Сессию `613ec6a5-…` **не** прикладываем: она о другом.
+
+Репозиторий для сдачи — приватный, с доступом для TaxDome: в логах есть личные данные.
 
 Во время работы файлы не трогаем. В самом конце, последним шагом перед сдачей и по
 просьбе пользователя:
@@ -228,8 +261,8 @@ Python 3.14, `uv`, src-layout (`src/tax_dom/`). Модульная гексаг
 
 ## Архитектура: модули по доменам
 
-Основной модуль — `payments`, рядом маленький `auth` (проверка API-ключа, те же правила
-слоёв, только нужные файлы). Отдельный `firms` не заводим: фирма здесь только
+Основной модуль — `payments`, рядом маленький `auth` (проверка API-ключа:
+зависимость и файл запроса, без портов и сервиса). Отдельный `firms` не заводим: фирма здесь только
 участник платежа с балансом. Структура плоская, один файл на роль.
 
 ```
@@ -360,7 +393,7 @@ tests/                      # mirrors src/tax_dom
 
 ## Pydantic и конфигурация
 - Все модели на границах — Pydantic v2.
-- Command — `extra="forbid"`, `frozen=True`; DTO — `frozen=True`; доменная модель —
+- Command — `extra="ignore"`, `frozen=True`; DTO — `frozen=True`; доменная модель —
   `extra="forbid"`, `validate_assignment=True`.
 - Раздельные модели на каждое действие (`CreateXCommand` / `XDTO`). Command = тело
   запроса; контекст из пути/заголовков передаётся в сервис отдельными аргументами.
@@ -397,6 +430,7 @@ tests/                      # mirrors src/tax_dom
   глубокие `Mock()`-цепочки.
 - **Обязательные сценарии:**
   - пример из задания: 201 и точные балансы трёх фирм;
+  - два экземпляра приложения с отдельными пулами работают с одной БД;
   - средств ровно хватает → 201; не хватает одного цента → 422, балансы и `payments`
     не изменились;
   - неизвестный получатель среди валидных → 422 и никаких следов в БД;
diff --git a/README.md b/README.md
index e69de29..299814e 100644
--- a/README.md
+++ b/README.md
@@ -0,0 +1,27 @@
+# Firm Payments
+
+A web service that lets an accounting firm pay many other firms in one request: either every
+payment is applied, or none is.
+
+> Work in progress. The notes below are collected while the service is being built; the
+> solution overview and run instructions will follow.
+
+## Assumptions
+
+- All balances live in our own database, so one database transaction is enough: there are no
+  external payment providers to coordinate with.
+- The brief does not mention access control. Moving money for anyone who knows a firm's UUID
+  felt wrong, so each firm has its own API key and can only pay from its own balance.
+- The brief sets no limit on the number of payments. We accept up to 1000 per request, so that
+  a single request cannot hold locks on many firms for long.
+- The same payee may appear several times in a request, as in the sample.
+- Unknown JSON fields are ignored.
+
+## Possible improvements
+
+- **Store denied requests.** They matter for support and auditing (who tried to pay whom, and
+  why it was refused), so they deserve a place in the database and not only in the logs. The
+  brief does not ask for it, so we left it out: a denied request rolls back and is only logged.
+- Issue, rotate and revoke API keys; add users and roles.
+- Keep a double-entry ledger, so that every balance can be derived from its history.
+- Add metrics, tracing and rate limiting.
````

</details>

<details><summary>Tool result</summary>

```
==> /private/tmp/claude-501/s/373267373101/scratchpad/ruff.txt <==
All checks passed!

==> /private/tmp/claude-501/s/373267373101/scratchpad/fmt.txt <==
16 files already formatted

==> /private/tmp/claude-501/s/373267373101/scratchpad/pyright.txt <==
0 errors, 0 warnings, 0 informations

==> /private/tmp/claude-501/s/373267373101/scratchpad/mypy.txt <==
Success: no issues found in 14 source files
pytest 11/12
.............                                                            [100%]
13 passed in 1.73s
bad utf8 400 {"error_code":"bad_request","message":"There was an error parsing the body","details":{}}
surrogate key 422 {"error_code":"invalid_request","message":"The request is malformed.","details":{"errors":[{"location":["body"],"type":"string_unicode","message":"Input should be a valid string, unable to parse raw d
surrogate val 500 {"error_code":"internal_error","message":"Unexpected server error.","details":{}}
deep 400 {"error_code":"bad_request","message":"There was an error parsing the body","details":{}}
bigint 400 {"error_code":"bad_request","message":"There was an error parsing the body","details":{}}
NaN 422 {"error_code":"invalid_request","message":"The request is malformed.","details":{"errors":[{"location":["body","amount"],"type":"string_type","message":"Input should be a valid string"}]}}
empty 422 {"error_code":"invalid_request","message":"The request is malformed.","details":{"errors":[{"location":["body"],"type":"missing","message":"Field required"}]}}
/odd 500 {"error_code":"internal_error","message":"Unexpected server error.","details":{}}
/nobody 304 {"error_code":"not_modified","message":"Not Modified","details":{}}
/missing 404 {"error_code":"not_found","message":"Not Found","details":{}}
{'200': {'description': 'Successful Response', 'content': {'application/json': {'schema': {'type': 'string', 'title': 'Response E E Post'}}}}, '422': {'description': 'Validation Error', 'content': {'application/json': {'schema': {'$ref': '#/components/schemas/
postgresql+psycopg:///db ERR 1 validation error for Settings
database_url
  Input should be a valid URL, empty host [type=url_parsing]
    For further information visit https://errors.pydantic.dev/2.14/v/url_parsing
postgresql+psycopg://u:p%40w@h1:1,h2:2/db -> postgresql+psycopg://u:p%40w@h1:1,h2:2/db
postgresql+psycopg://h -> postgresql+psycopg://h
```

</details>

### Tool call: Bash · Identify the failed run and check the session log list · 20:01:11

```shell
S=/private/tmp/claude-501/s/373267373101/scratchpad
grep -lE "[0-9]+ (errors?|failed)" $S/t*.txt | xargs tail -n 7
git diff --stat 290acf8 HEAD -- src tests pyproject.toml uv.lock | tail -1; echo "code diff above (empty = none)"
cd ~/.claude/projects/-Users-nikitarozkov-PycharmProjects-tax-dom && ls -lt *.jsonl
grep -l "этот чат у нас будет для проведения ревью" *.jsonl
grep -n "Не держать соединение" -A3 /Users/nikitarozkov/PycharmProjects/tax_dom/CLAUDE.md
```

<details><summary>Tool result</summary>

```
.venv/lib/python3.14/site-packages/testcontainers/core/docker_client.py:372: ConnectionError
=========================== short test summary info ============================
ERROR tests/shared/test_db.py::test_request_session_applies_database_timeouts[lock_timeout-2s]
ERROR tests/shared/test_db.py::test_request_session_applies_database_timeouts[statement_timeout-5s]
ERROR tests/shared/test_db.py::test_request_session_applies_database_timeouts[idle_in_transaction_session_timeout-10s]
ERROR tests/shared/test_db.py::test_handler_threads_do_not_exceed_connection_pool
9 passed, 4 errors in 0.31s
code diff above (empty = none)
-rw-------  1 nikitarozkov  staff   723388 Dec 22 21:01 6ac55f0e-8fdf-45ba-851a-b5c7d83aeb79.jsonl
-rw-------  1 nikitarozkov  staff  5155936 Dec 22 21:00 17d479f1-4dbb-4dd1-a229-4b64048c2e1b.jsonl
-rw-------@ 1 nikitarozkov  staff  4848522 Dec 22 20:03 613ec6a5-80c1-458e-a8a7-071314d524a5.jsonl
6ac55f0e-8fdf-45ba-851a-b5c7d83aeb79.jsonl
369:- **Не держать соединение между зависимостью и хендлером:** они выполняются в разных
370-  потоках, и под нагрузкой запросы с соединением ждали бы потоков, занятых ожиданием
371-  соединения. Зависимость, читающая БД (проверка API-ключа), завершает свою транзакцию.
372-- `response_model` / аннотация возврата у каждого роута; явный `status_code`
Shell cwd was reset to /Users/nikitarozkov/PycharmProjects/tax_dom
```

</details>

## Claude · 20:01:20

## Повторное ревью `feat/app-skeleton`

**Вердикт: сливать пока рано, замечания 1–3 не исправлены.** С прошлого раза добавились только `c98b5c5` (`CLAUDE.md`, `README.md`) и merge из `main`. В `src/` и `tests/` изменений нет, незакоммиченных файлов тоже. Возможно, правки по ревью ещё не закоммичены в эту ветку.

### Прошлые замечания

| # | Замечание | Сейчас |
|---|---|---|
| 1 | Нестабильные тесты (Ryuk) | Упал 1 прогон из 12 с той же ошибкой `Port mapping ... 8080` |
| 2 | Пул встаёт, если транзакция не завершена до `return` | Код и правило в `CLAUDE.md:369` прежние |
| 3 | 400 вместо 422 на некорректном теле | Воспроизводится |
| 4 | `HTTPStatus` падает на нестандартном коде | Воспроизводится, это мелочь |

`ruff`, `pyright` и `mypy` чистые.

Новые решения повышают важность двух пунктов:
- **Пункт 1:** запланирован GitHub Actions на каждый push, и та же гонка может случайно ронять CI.
- **Пункт 2:** `GET /health` с `SELECT 1` попадает ровно в этот сценарий: прочитал и вернул ответ без commit. Повтор по ключу идемпотентности тоже.

### Замечания к документам

1. **Порядок платежей при повторе (стоит решить до миграций).** Ответ обещан «в порядке запроса», а на повторе собирается из `payments`, где порядок явно не хранится. Сортировка по `id` сработает, только если `id` выданы в порядке запроса. Надёжнее добавить колонку `position` с `UNIQUE (bulk_payment_id, position)`. Если колонка не нужна, запишите сортировку по `id` как правило и проверьте её тестом. Для первого ответа `RETURNING` тоже не гарантирует порядок: в SQLAlchemy нужен `sort_by_parameter_order=True`.
2. **Формат `amount`.** По правилу «1–12 ASCII-цифр» значение `"007"` подходит, но оно указано среди негодных. Нужно дописать «без ведущих нулей».
3. **`description`.** Кроме NUL, нужно запретить одиночные суррогаты (`"\ud800"`): в UTF-8 они не кодируются, и запрос закончится ошибкой 500.
4. **Логи AI-сессий.** Эта сессия ревью, `6ac55f0e-8fdf-45ba-851a-b5c7d83aeb79.jsonl`, относится к заданию, но в списке её нет. По вашему же правилу её нужно дописать.

Остальные решения согласованы. Хранить ключ идемпотентности в `bulk_payments` проще, чем в отдельной таблице, а 1000 максимальных сумм действительно помещаются в `BIGINT`.

**Что дальше:** исправить 1–3 в этой ветке. Замечания к документам можно внести в `main`, но порядок платежей лучше решить до этапа со схемой БД.

## User · 20:01:44

исправляем все 4

## Claude · 20:01:58

Спискa по четыре пункта было два: замечания к коду и замечания к документам. Исправляю оба, отдельными коммитами. Сначала убеждаюсь, что ветку параллельно никто не меняет, и смотрю, как testcontainers читает настройку Ryuk.

### Tool call: Bash · Check tree state, Ryuk config and doc lines to edit · 20:02:00

```shell
git status --short; git branch --show-current; git log --oneline -2
grep -rn "ryuk_disabled" .venv/lib/python3.14/site-packages/testcontainers/core/*.py
grep -n "^testcontainers_config\|^class TestcontainersConfiguration" .venv/lib/python3.14/site-packages/testcontainers/core/config.py
grep -n "amount\` —\|description\` обяз\|Ответ на повтор\|RETURNING\|bulk_payment_id\|один \`INSERT\|одним \`INSERT\|17d479f1\|реализация\. Сессию\|Не держать соединение\|порядке запроса" CLAUDE.md
sed -n 81,91p CLAUDE.md; sed -n 195,203p CLAUDE.md
```

<details><summary>Tool result</summary>

```
feat/app-skeleton
1c05aa5 Merge branch 'main' into feat/app-skeleton
c98b5c5 docs: record the final design decisions
.venv/lib/python3.14/site-packages/testcontainers/core/config.py:107:    _ryuk_disabled: Optional[bool] = None
.venv/lib/python3.14/site-packages/testcontainers/core/config.py:149:    def ryuk_disabled(self) -> bool:
.venv/lib/python3.14/site-packages/testcontainers/core/config.py:150:        if self._ryuk_disabled is not None:
.venv/lib/python3.14/site-packages/testcontainers/core/config.py:151:            return bool(self._ryuk_disabled)
.venv/lib/python3.14/site-packages/testcontainers/core/config.py:152:        self._ryuk_disabled = self._render_bool("TESTCONTAINERS_RYUK_DISABLED", "ryuk.disabled")
.venv/lib/python3.14/site-packages/testcontainers/core/config.py:153:        return self._ryuk_disabled
.venv/lib/python3.14/site-packages/testcontainers/core/config.py:155:    @ryuk_disabled.setter
.venv/lib/python3.14/site-packages/testcontainers/core/config.py:156:    def ryuk_disabled(self, value: bool) -> None:
.venv/lib/python3.14/site-packages/testcontainers/core/config.py:157:        self._ryuk_disabled = value
.venv/lib/python3.14/site-packages/testcontainers/core/config.py:185:        "RYUK_DISABLED": "ryuk_disabled",
.venv/lib/python3.14/site-packages/testcontainers/core/container.py:245:        if not c.ryuk_disabled and self.image != c.ryuk_image:
91:class TestcontainersConfiguration:
174:testcontainers_config: Final = TestcontainersConfiguration()
43:  получатель, сумма, описание) в порядке запроса. Баланс плательщика не возвращаем.
70:  `UNIQUE (payer_firm_id, idempotency_key)`. Ответ на повтор собираем из `payments`.
81:- `amount` — **только строка**: 1–12 ASCII-цифр и необязательные 1–2 знака после точки,
89:- `description` обязателен, пустая строка допустима, максимум 1000 символов, символ NUL
102:4. Обновить балансы, вставить `bulk_payments` и одним `INSERT` платежи, commit.
125:- `payments.bulk_payment_id` — FK, связывает платежи одного запроса.
129:- На `payments` один индекс — по `bulk_payment_id`: по нему собираем ответ на повтор.
198:- `17d479f1-4dbb-4dd1-a229-4b64048c2e1b.jsonl` — разбор задания, адаптация CLAUDE.md,
199:  реализация. Сессию `613ec6a5-…` **не** прикладываем: она о другом.
369:- **Не держать соединение между зависимостью и хендлером:** они выполняются в разных
- `amount` — **только строка**: 1–12 ASCII-цифр и необязательные 1–2 знака после точки,
  строго больше нуля. Годятся `"300"`, `"5800.5"`, `"0.50"`; не годятся JSON-число, `".5"`,
  `"5."`, `"007"`, `"+5"`, `"1,000"`, пробелы, экспонента. 1000 таких сумм помещаются в
  `BIGINT`.
- Строка → `Decimal` → `int` центов один раз, на границе. Дальше только центы.
- `payments` — от 1 до 1000 элементов, больше → 422. В задании лимита нет: это наше
  допущение (README), чтобы один запрос не держал долго блокировки многих фирм.
- UUID нормализуется к каноничной строке в нижнем регистре: в БД он хранится как `TEXT`.
- `description` обязателен, пустая строка допустима, максимум 1000 символов, символ NUL
  запрещён (Postgres его не хранит).
- Неизвестные поля JSON **игнорируем**: все известные обязательны, опечатка и так даст 422.
сам, вне репозитория: `~/.claude/projects/-Users-nikitarozkov-PycharmProjects-tax-dom/`.

Сессии, которые нужно приложить (новую сессию по заданию — дописать сюда):
- `17d479f1-4dbb-4dd1-a229-4b64048c2e1b.jsonl` — разбор задания, адаптация CLAUDE.md,
  реализация. Сессию `613ec6a5-…` **не** прикладываем: она о другом.

Репозиторий для сдачи — приватный, с доступом для TaxDome: в логах есть личные данные.

Во время работы файлы не трогаем. В самом конце, последним шагом перед сдачей и по
```

</details>

## Claude · 20:02:02

Сначала тесты: они должны упасть на текущем коде.

### Tool call: Bash · Add regression tests and confirm they fail · 20:02:07

```shell
cat > /private/tmp/claude-501/s/373267373101/scratchpad/edit_tests.py <<'E'
from pathlib import Path
def sub(path, pairs):
    p=Path(path); s=p.read_text()
    for a,b in pairs:
        assert s.count(a)==1,(path,a,s.count(a)); s=s.replace(a,b)
    p.write_text(s)
sub("tests/shared/test_error_handlers.py",[
("from fastapi import FastAPI\n","from fastapi import FastAPI, HTTPException\n"),
('''        raise RuntimeError("internal secret")
''','''        raise RuntimeError("internal secret")

    @app.post("/custom-status")
    def custom_status() -> None:  # pyright: ignore[reportUnusedFunction] - route
        raise HTTPException(status_code=499, detail="Client closed request.")
'''),
('''def test_malformed_json_returns_422(client: TestClient) -> None:
    response = client.post("/echo", content="{", headers={"Content-Type": "application/json"})
''','''@pytest.mark.parametrize(
    "content",
    [
        pytest.param(b"{", id="truncated"),
        pytest.param(b'{"amount": "\\xff"}', id="invalid-utf8"),
        pytest.param(b"[" * 200_000, id="too-deep"),
        pytest.param(b'{"amount": ' + b"1" * 5_000 + b"}", id="huge-integer"),
    ],
)
def test_unparsable_body_returns_422(client: TestClient, content: bytes) -> None:
    response = client.post("/echo", content=content, headers={"Content-Type": "application/json"})
'''),
('''def test_unexpected_error_returns_500''','''def test_non_standard_http_status_is_preserved(client: TestClient) -> None:
    response = client.post("/custom-status")

    assert response.status_code == 499
    assert response.json()["error_code"] == "http_error"


def test_unexpected_error_returns_500'''),
])
E
python3 /private/tmp/claude-501/s/373267373101/scratchpad/edit_tests.py && uv run pytest -q tests/shared/test_error_handlers.py 2>&1 | tail -8
```

<details><summary>Tool result</summary>

```
tests/shared/test_error_handlers.py:87: AssertionError
=========================== short test summary info ============================
FAILED tests/shared/test_error_handlers.py::test_unparsable_body_returns_422[invalid-utf8]
FAILED tests/shared/test_error_handlers.py::test_unparsable_body_returns_422[too-deep]
FAILED tests/shared/test_error_handlers.py::test_unparsable_body_returns_422[huge-integer]
FAILED tests/shared/test_error_handlers.py::test_non_standard_http_status_is_preserved
4 failed, 5 passed in 0.12s
```

</details>

## Claude · 20:02:09

Четыре теста падают, как и ожидалось. Теперь исправления в коде и документах.

### Tool call: Bash · Apply fixes, run all checks and repeat the test suite · 20:02:25

```shell
cat > /private/tmp/claude-501/s/373267373101/scratchpad/edit_src.py <<'E'
from pathlib import Path
def sub(path, pairs):
    p=Path(path); s=p.read_text()
    for a,b in pairs:
        assert s.count(a)==1,(path,a,s.count(a)); s=s.replace(a,b)
    p.write_text(s)
sub("src/tax_dom/shared/error_handlers.py",[
('''    return _error_response(
        HTTPStatus.UNPROCESSABLE_ENTITY,
        error_code="invalid_request",
        message="The request is malformed.",
        details={"errors": errors},
    )
''','''    return _malformed_request_response({"errors": errors})


def _malformed_request_response(details: Mapping[str, object] | None = None) -> JSONResponse:
    return _error_response(
        HTTPStatus.UNPROCESSABLE_ENTITY,
        error_code="invalid_request",
        message="The request is malformed.",
        details=details,
    )
'''),
('''    status = HTTPStatus(exc.status_code)
    return _error_response(
        status, error_code=status.name.lower(), message=str(exc.detail), headers=exc.headers
    )
''','''    if exc.status_code == HTTPStatus.BAD_REQUEST:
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
'''),
])
sub("src/tax_dom/main.py",[
('''        # threads than connections the surplus would only wait for the pool and time out.
''','''        # threads than connections the surplus would only wait for the pool and time out.
        # This holds only if a handler ends its transaction before returning: FastAPI validates
        # the response in the same pool, while the session is still open.
''')])
sub("src/tax_dom/shared/dependencies.py",[
('''    """Yield one session per request; anything not committed by a service is rolled back."""
''','''    """Yield one session per request; anything not committed by a service is rolled back.

    The session is closed only after the response has been validated, which needs a free thread.
    Commit or roll back before returning, reads included: otherwise finished requests keep their
    connections while waiting for threads that are themselves waiting for a connection.
    """
''')])
sub("tests/conftest.py",[
("import os\nimport sys\nfrom collections","from collections"),
("from testcontainers.community.postgres import PostgresContainer\n","from testcontainers.community.postgres import PostgresContainer\nfrom testcontainers.core.config import testcontainers_config\n"),
('''if sys.platform == "darwin":
    # Docker runs in a VM on macOS: the host socket path cannot be mounted into the cleanup
    # container of testcontainers, while the standard path exists inside the VM.
    os.environ.setdefault("TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE", "/var/run/docker.sock")
''','''# The cleanup container (Ryuk) fails at random: testcontainers may ask for its port before Docker
# has published it. The fixture below removes the database itself; only a killed run leaks it.
testcontainers_config.ryuk_disabled = True
''')])
sub("CLAUDE.md",[
('1–12 ASCII-цифр и необязательные 1–2 знака после точки,\n  строго больше нуля.','1–12 ASCII-цифр без ведущих нулей и необязательные 1–2\n  знака после точки, строго больше нуля.'),
('максимум 1000 символов, символ NUL\n  запрещён (Postgres его не хранит).','максимум 1000 символов. Запрещены\n  символ NUL (Postgres его не хранит) и одиночные суррогаты вроде `"\\ud800"` (не кодируются\n  в UTF-8): без проверки это 500 вместо 422.'),
('Ответ на повтор собираем из `payments`.','Ответ на повтор собираем из `payments`\n  с сортировкой по `position`.'),
('- `payments.bulk_payment_id` — FK, связывает платежи одного запроса.\n','- `payments.bulk_payment_id` — FK, связывает платежи одного запроса.\n- `payments.position` — номер платежа в запросе, `UNIQUE (bulk_payment_id, position)`. Порядок\n  хранится явно: на порядок `id` и строк `RETURNING` при пакетной вставке не полагаемся.\n'),
('- На `payments` один индекс — по `bulk_payment_id`: по нему собираем ответ на повтор.','- Отдельных индексов на `payments` нет: ответ на повтор собираем по индексу этого `UNIQUE`.'),
('реализация. Сессию `613ec6a5-…` **не** прикладываем: она о другом.\n','реализация. Сессию `613ec6a5-…` **не** прикладываем: она о другом.\n- `6ac55f0e-8fdf-45ba-851a-b5c7d83aeb79.jsonl` — ревью веток и правки по нему.\n'),
('соединения. Зависимость, читающая БД (проверка API-ключа), завершает свою транзакцию.\n','соединения. Зависимость, читающая БД (проверка API-ключа), завершает свою транзакцию.\n- **Завершать транзакцию до возврата из хендлера на любом успешном пути**, включая чтение:\n  повтор по ключу идемпотентности, `GET /health`. FastAPI проверяет ответ в том же пуле\n  потоков, а сессия закрывается позже, поэтому без commit/rollback пул встаёт. Порт\n  транзакции — контекстный менеджер, который сам делает commit или rollback на выходе.\n'),
])
E
python3 /private/tmp/claude-501/s/373267373101/scratchpad/edit_src.py
S=/private/tmp/claude-501/s/373267373101/scratchpad
uv run ruff format .; uv run ruff check . & uv run pyright & uv run mypy & wait
rm -f $S/t*.txt
run(){ for i in 1 2 3 4 5; do uv run pytest -q -p no:cacheprovider >$S/t$1$i.txt 2>&1 && echo ok || echo FAIL; done; }
(run a & run b & run c & wait) | sort | uniq -c
tail -n 3 $S/ta1.txt
docker ps --format '{{.Names}} {{.Image}}'
git diff --stat; git diff CLAUDE.md
```

<details><summary>Tool result</summary>

```
16 files left unchanged
All checks passed!
Success: no issues found in 14 source files
0 errors, 0 warnings, 0 informations
  15 ok
.................                                                        [100%]
17 passed in 3.06s
[redacted]-postgres-1 postgres:17-alpine
 CLAUDE.md                            | 21 +++++++++++++++------
 src/tax_dom/main.py                  |  2 ++
 src/tax_dom/shared/dependencies.py   |  7 ++++++-
 src/tax_dom/shared/error_handlers.py | 17 ++++++++++++++---
 tests/conftest.py                    | 10 ++++------
 tests/shared/test_error_handlers.py  | 26 +++++++++++++++++++++++---
 6 files changed, 64 insertions(+), 19 deletions(-)
diff --git a/CLAUDE.md b/CLAUDE.md
index e2e4562..210b7be 100644
--- a/CLAUDE.md
+++ b/CLAUDE.md
@@ -67,7 +67,8 @@ Python 3.14, `uv`, src-layout (`src/tax_dom/`). Модульная гексаг
 Защищает от двойного списания при повторе запроса после потерянного ответа.
 - Заголовок `Idempotency-Key` **необязательный**; без него поведение ровно по заданию.
 - Отдельной таблицы нет: в `bulk_payments` лежат необязательный ключ и хеш запроса,
-  `UNIQUE (payer_firm_id, idempotency_key)`. Ответ на повтор собираем из `payments`.
+  `UNIQUE (payer_firm_id, idempotency_key)`. Ответ на повтор собираем из `payments`
+  с сортировкой по `position`.
 - Ключ ищем **после** блокировки плательщика: параллельные дубли выстраиваются в очередь
   на его строке. `UNIQUE` — последняя линия обороны.
 - Тот же ключ и тот же запрос → прежний ответ 201 с тем же `id`, без нового списания. Тот
@@ -78,16 +79,17 @@ Python 3.14, `uv`, src-layout (`src/tax_dom/`). Модульная гексаг
 - Отказ ключ не занимает: после пополнения баланса повтор может пройти.
 
 ### Валидация входа
-- `amount` — **только строка**: 1–12 ASCII-цифр и необязательные 1–2 знака после точки,
-  строго больше нуля. Годятся `"300"`, `"5800.5"`, `"0.50"`; не годятся JSON-число, `".5"`,
+- `amount` — **только строка**: 1–12 ASCII-цифр без ведущих нулей и необязательные 1–2
+  знака после точки, строго больше нуля. Годятся `"300"`, `"5800.5"`, `"0.50"`; не годятся JSON-число, `".5"`,
   `"5."`, `"007"`, `"+5"`, `"1,000"`, пробелы, экспонента. 1000 таких сумм помещаются в
   `BIGINT`.
 - Строка → `Decimal` → `int` центов один раз, на границе. Дальше только центы.
 - `payments` — от 1 до 1000 элементов, больше → 422. В задании лимита нет: это наше
   допущение (README), чтобы один запрос не держал долго блокировки многих фирм.
 - UUID нормализуется к каноничной строке в нижнем регистре: в БД он хранится как `TEXT`.
-- `description` обязателен, пустая строка допустима, максимум 1000 символов, символ NUL
-  запрещён (Postgres его не хранит).
+- `description` обязателен, пустая строка допустима, максимум 1000 символов. Запрещены
+  символ NUL (Postgres его не хранит) и одиночные суррогаты вроде `"\ud800"` (не кодируются
+  в UTF-8): без проверки это 500 вместо 422.
 - Неизвестные поля JSON **игнорируем**: все известные обязательны, опечатка и так даст 422.
 - Повтор получателя в запросе **допустим**: платежи — отдельные строки, зачисление —
   сумма по получателю.
@@ -123,10 +125,12 @@ Python 3.14, `uv`, src-layout (`src/tax_dom/`). Модульная гексаг
 строка на проведённый запрос: плательщик, `total_cents`, `created_at`, ключ идемпотентности
 и хеш запроса), `api_keys`. Осознанные отличия от задания (объяснить в README):
 - `payments.bulk_payment_id` — FK, связывает платежи одного запроса.
+- `payments.position` — номер платежа в запросе, `UNIQUE (bulk_payment_id, position)`. Порядок
+  хранится явно: на порядок `id` и строк `RETURNING` при пакетной вставке не полагаемся.
 - `BIGINT` вместо `INTEGER` для центов: 32 бита кончаются примерно на $21,5 млн.
 - `NOT NULL` везде, `UNIQUE (firms.uuid)`, FK из `payments` на `firms`.
 - `CHECK`: `balance_cents >= 0`, `amount_cents > 0`, `payer_firm_id <> payee_firm_id`.
-- На `payments` один индекс — по `bulk_payment_id`: по нему собираем ответ на повтор.
+- Отдельных индексов на `payments` нет: ответ на повтор собираем по индексу этого `UNIQUE`.
 - Сид из задания вставляет явные `id` — он не должен ломать генерацию следующих.
 
 ### Запуск
@@ -197,6 +201,7 @@ Python 3.14, `uv`, src-layout (`src/tax_dom/`). Модульная гексаг
 Сессии, которые нужно приложить (новую сессию по заданию — дописать сюда):
 - `17d479f1-4dbb-4dd1-a229-4b64048c2e1b.jsonl` — разбор задания, адаптация CLAUDE.md,
   реализация. Сессию `613ec6a5-…` **не** прикладываем: она о другом.
+- `6ac55f0e-8fdf-45ba-851a-b5c7d83aeb79.jsonl` — ревью веток и правки по нему.
 
 Репозиторий для сдачи — приватный, с доступом для TaxDome: в логах есть личные данные.
 
@@ -369,6 +374,10 @@ tests/                      # mirrors src/tax_dom
 - **Не держать соединение между зависимостью и хендлером:** они выполняются в разных
   потоках, и под нагрузкой запросы с соединением ждали бы потоков, занятых ожиданием
   соединения. Зависимость, читающая БД (проверка API-ключа), завершает свою транзакцию.
+- **Завершать транзакцию до возврата из хендлера на любом успешном пути**, включая чтение:
+  повтор по ключу идемпотентности, `GET /health`. FastAPI проверяет ответ в том же пуле
+  потоков, а сессия закрывается позже, поэтому без commit/rollback пул встаёт. Порт
+  транзакции — контекстный менеджер, который сам делает commit или rollback на выходе.
 - `response_model` / аннотация возврата у каждого роута; явный `status_code`
   (201 на создание, 204 без тела); `responses=` для ошибок.
 - Параметры — через `Annotated[..., Path(...)]`, `Query(...)` с ограничениями.
[This command modified 1 file you've previously read: CLAUDE.md. Call Read before editing.]
```

</details>

## Claude · 20:02:42

Все 15 прогонов зелёные, проверки чистые. Поправлю две шероховатости в тексте `CLAUDE.md` и закоммичу.

### Tool call: Bash · Polish docs, commit in three steps and rerun tests · 20:02:46

```shell
python3 - <<'E'
from pathlib import Path
p=Path("CLAUDE.md"); s=p.read_text()
for a,b in [
("по индексу этого `UNIQUE`.","по индексу\n  `UNIQUE (bulk_payment_id, position)`."),
('''строго больше нуля. Годятся `"300"`, `"5800.5"`, `"0.50"`; не годятся JSON-число, `".5"`,
  `"5."`, `"007"`, `"+5"`, `"1,000"`, пробелы, экспонента. 1000 таких сумм помещаются в
  `BIGINT`.''','''строго больше нуля. Годятся `"300"`, `"5800.5"`, `"0.50"`; не годятся
  JSON-число, `".5"`, `"5."`, `"007"`, `"+5"`, `"1,000"`, пробелы, экспонента. 1000 таких
  сумм помещаются в `BIGINT`.'''),
]:
    assert s.count(a)==1,a; s=s.replace(a,b)
p.write_text(s)
E
T='Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>'
set -e
git add tests/conftest.py && git commit -qm "test: disable the flaky testcontainers cleanup container" -m "$T"
git add src/tax_dom/shared/error_handlers.py tests/shared/test_error_handlers.py && git commit -qm "fix: return 422 for every unparsable body and keep non-standard statuses" -m "$T"
git add src/tax_dom/main.py src/tax_dom/shared/dependencies.py CLAUDE.md && git commit -qm "docs: require ending the transaction before returning and refine the data rules" -m "$T"
git status --short; git log --oneline -4; uv run pytest -q | tail -2
```

<details><summary>Tool result</summary>

```
09e49dd docs: require ending the transaction before returning and refine the data rules
6a184bf fix: return 422 for every unparsable body and keep non-standard statuses
932765e test: disable the flaky testcontainers cleanup container
1c05aa5 Merge branch 'main' into feat/app-skeleton
.................                                                        [100%]
17 passed in 1.63s
```

</details>

## Claude · 20:02:56

Исправил все четыре замечания к коду и заодно четыре замечания к документам: списков было два, а вы не уточнили, какой имели в виду. Всё в `feat/app-skeleton`, тремя локальными коммитами, без push. `ruff`, `pyright` и `mypy` чистые, `pytest` прошёл 15 раз из 15 (в три потока).

### Код
1. **Нестабильные тесты** (`932765e`). Ryuk отключён в `conftest.py`, обход с сокетом для macOS удалён. Если убить прогон через `kill -9`, контейнер с БД придётся удалить вручную.
2. **Пул встаёт без commit/rollback** (`09e49dd`). **Пока это только правило, код его не обеспечивает.** Транзакцию нужно завершать до возврата из хендлера, в том числе при чтении. Правило записано в `CLAUDE.md`, в докстринге `get_session` и в комментарии в `main.py`. Обеспечит его порт транзакции как контекстный менеджер на этапе сервиса, а в `/health` транзакцию надо завершать явно.
3. **400 вместо 422** (`6a184bf`). Любое нечитаемое тело теперь даёт 422 `invalid_request`. Любой `HTTPException(400)` в приложении тоже станет 422, потому что кода 400 в нашем контракте нет.
4. **Нестандартные HTTP-коды** (`6a184bf`). Статус сохраняется, `error_code` будет `http_error`.

Для пунктов 3 и 4 тесты написаны до исправления: сначала они падали, теперь проходят.

### Документы (`09e49dd`)
- **Порядок платежей:** в схему добавлена колонка `payments.position` с `UNIQUE (bulk_payment_id, position)`. Отдельный индекс по `bulk_payment_id` больше не нужен. Это решение по схеме, проверьте его: если колонка не нужна, правку легко откатить до миграций.
- **`amount`:** добавлено «без ведущих нулей».
- **`description`:** запрещены одиночные суррогаты.
- **Логи:** эта сессия добавлена в список для сдачи.

С моей стороны замечаний, мешающих слиянию, больше нет. Но эти правки писал я сам, поэтому перед слиянием в `main` просмотрите три коммита.

## User · 20:06:59

Проведи ревью ветки feat/database-schema относительно main по правилам из CLAUDE.md.

### Tool call: Bash · Show branch state and diff against main · 20:07:01

```shell
git status --short; git branch -a; git log --oneline --graph -12 --all; echo; git log --oneline main..feat/database-schema; git diff --stat main...feat/database-schema; git diff main...feat/database-schema -- . ':!uv.lock'
```

### Tool call: Bash · Read current project rules and locate the brief · 20:07:01

```shell
sed -n 1,175p CLAUDE.md; ls *.pdf 2>/dev/null
```

<details><summary>Tool result</summary>

```
# Инструкции для Claude (проект tax_dom)

Тестовое задание TaxDome «Firm Payments»: веб-сервис массовых платежей между фирмами.
Python 3.14, `uv`, src-layout (`src/tax_dom/`). Модульная гексагональная архитектура
**в облегчённом виде**: слой вводим только там, где он окупается. DI — встроенный
`Depends`. Источник требований — PDF с заданием; при расхождении с этим файлом прав PDF.

---

## Задача и границы
Один use case: фирма одним запросом платит нескольким фирмам. Хватает средств на **все**
платежи → 201, иначе отклоняется **весь** запрос → 422.

- Балансы живут в нашей БД, внешних платёжных систем нет. Поэтому всё делает **одна
  синхронная транзакция**; saga, outbox, очереди и фоновые задачи не нужны.
- Сервис работает в нескольких инстансах за балансировщиком.
- **Вне границ** (описать в README как допущения/улучшения): выпуск, ротация и
  отзыв API-ключей, пользователи и роли, CRUD фирм, чтение истории, другие валюты, внешние выплаты,
  полноценная двойная запись (ledger).

### Инварианты
1. Баланс фирмы никогда не отрицательный.
2. Запрос применяется целиком или не оставляет в БД никаких следов.
3. Сумма балансов всех фирм до и после запроса одинакова.
4. Списание у плательщика = `bulk_payments.total_cents` = сумма его `payments` = сумма
   зачислений.

### Осознанно не делаем (не добавлять без просьбы пользователя)
- **Сохранение отклонённых запросов.** Отказ — это `ROLLBACK` и строка в логе. В README
  указать как ценное улучшение: такие запросы важны, и хранить их стоило бы не только в
  логах, но задание этого не требует.
- Заголовок `Idempotency-Replayed`, срок действия ключей идемпотентности, повторы
  транзакции внутри сервиса, nginx в compose, метрики и трассировка.

---

## Архитектурные решения

### Контракт API
- `POST /bulk-payments`, тело — ровно по заданию.
- **201** — деньги уже переведены (commit выполнен до отправки ответа). Тело: `id` и
  `created_at` массового платежа, `payer_firm_uuid`, общая сумма, список платежей (`id`,
  получатель, сумма, описание) в порядке запроса. Баланс плательщика не возвращаем.
- **422** — любой отклонённый запрос. Причины различаем по `error_code`: ошибка формата,
  неизвестная фирма, платёж самому себе, недостаточно средств.
- Единый формат ошибки: `error_code`, `message`, `details`. Стандартный 422 от FastAPI
  приводим к нему же.
- В отказе перечисляем **всех** неизвестных получателей сразу. При нехватке средств
  возвращаем требуемую сумму, но не текущий баланс.
- **401** — нет API-ключа или он неизвестен; **403** — ключ принадлежит не фирме из
  `payer_firm_uuid`.
- **503** — не дождались блокировки или сработал таймаут БД; запрос не применён, его можно
  повторить. Повторяет клиент, сервис сам транзакцию не перезапускает.
- `GET /health` — без ключа, делает `SELECT 1`; БД недоступна → 503.

### Доступ по API-ключу
В задании авторизации нет, это наше дополнение (объяснить в README).
- Обязательный заголовок `X-API-Key`. Ключ уникален и привязан к одной фирме; платить
  можно только от её имени.
- Таблица `api_keys`: FK на фирму, `UNIQUE` на хеш. Храним **только SHA-256** ключа: ключ
  случайный и длинный, поэтому медленный хеш не нужен. Ключи не логируем.
- Реализация — одна зависимость и небольшой файл запроса, **без** портов и сервиса.
- Сид создаёт демо-ключи трёх фирм. Они указаны в README вместе с готовым `curl`, чтобы
  проверяющий мог сразу отправить пример.

### Идемпотентность
Защищает от двойного списания при повторе запроса после потерянного ответа.
- Заголовок `Idempotency-Key` **необязательный**; без него поведение ровно по заданию.
- Отдельной таблицы нет: в `bulk_payments` лежат необязательный ключ и хеш запроса,
  `UNIQUE (payer_firm_id, idempotency_key)`. Ответ на повтор собираем из `payments`
  с сортировкой по `position`.
- Ключ ищем **после** блокировки плательщика: параллельные дубли выстраиваются в очередь
  на его строке. `UNIQUE` — последняя линия обороны.
- Тот же ключ и тот же запрос → прежний ответ 201 с тем же `id`, без нового списания. Тот
  же ключ с другим запросом → 422 с отдельным `error_code`.
- Сравниваем разобранные данные, а не текст JSON: `"300"` и `"300.00"` равны, порядок
  платежей значим.
- Ключ: 1–255 печатных ASCII-символов, иначе 422. Действует бессрочно.
- Отказ ключ не занимает: после пополнения баланса повтор может пройти.

### Валидация входа
- `amount` — **только строка**: 1–12 ASCII-цифр без ведущих нулей и необязательные 1–2
  знака после точки, строго больше нуля. Годятся `"300"`, `"5800.5"`, `"0.50"`; не годятся
  JSON-число, `".5"`, `"5."`, `"007"`, `"+5"`, `"1,000"`, пробелы, экспонента. 1000 таких
  сумм помещаются в `BIGINT`.
- Строка → `Decimal` → `int` центов один раз, на границе. Дальше только центы.
- `payments` — от 1 до 1000 элементов, больше → 422. В задании лимита нет: это наше
  допущение (README), чтобы один запрос не держал долго блокировки многих фирм.
- UUID нормализуется к каноничной строке в нижнем регистре: в БД он хранится как `TEXT`.
- `description` обязателен, пустая строка допустима, максимум 1000 символов. Запрещены
  символ NUL (Postgres его не хранит) и одиночные суррогаты вроде `"\ud800"` (не кодируются
  в UTF-8): без проверки это 500 вместо 422.
- Неизвестные поля JSON **игнорируем**: все известные обязательны, опечатка и так даст 422.
- Повтор получателя в запросе **допустим**: платежи — отдельные строки, зачисление —
  сумма по получателю.

### Конкуренция
Уровень изоляции — `READ COMMITTED` + пессимистичные блокировки строк. Порядок действий:
1. До транзакции: валидация, перевод в центы, подсчёт итога и сумм по получателям.
2. Одним запросом заблокировать плательщика и **всех** получателей:
   `SELECT ... ORDER BY id FOR UPDATE`.
3. По заблокированным данным: повтор по ключу идемпотентности, все ли фирмы найдены,
   хватает ли средств.
4. Обновить балансы, вставить `bulk_payments` и одним `INSERT` платежи, commit.

- Единый порядок `ORDER BY id` исключает дедлоки между такими запросами (A→B и B→A).
  Любой новый код, меняющий `firms`, обязан брать блокировки в том же порядке.
- Проверять баланс до взятия блокировки запрещено: это и есть двойное списание.
- От дедлоков защищает **порядок блокировок, а не таймаут**. Таймауты — страховка от
  долгого ожидания, стартовые значения (в `Settings`):
  - `lock_timeout = 2s` — ожидание одной блокировки; больше `deadlock_timeout` Postgres
    (1s), чтобы дедлок из-за ошибки в коде был виден как дедлок;
  - `statement_timeout = 5s` — весь запрос: `lock_timeout` считается на каждую строку
    отдельно, и ожидания могут сложиться;
  - `idle_in_transaction_session_timeout = 10s` — зависший воркер не держит блокировки.
- Известная цена: одновременные платежи одной популярной фирме выстраиваются в очередь.

### Граница транзакции
- Транзакцией управляет сервис через минимальный порт, не импортируя SQLAlchemy.
- Commit — **не** в `yield`-зависимости: она завершается после отправки ответа, и клиент
  мог бы получить 201 при упавшем commit.

### Схема БД
Четыре таблицы: `firms`, `payments` (имена колонок по заданию), `bulk_payments` (одна
строка на проведённый запрос: плательщик, `total_cents`, `created_at`, ключ идемпотентности
и хеш запроса), `api_keys`. Осознанные отличия от задания (объяснить в README):
- `payments.bulk_payment_id` — FK, связывает платежи одного запроса.
- `payments.position` — номер платежа в запросе, `UNIQUE (bulk_payment_id, position)`. Порядок
  хранится явно: на порядок `id` и строк `RETURNING` при пакетной вставке не полагаемся.
- `BIGINT` вместо `INTEGER` для центов: 32 бита кончаются примерно на $21,5 млн.
- `NOT NULL` везде, `UNIQUE (firms.uuid)`, FK из `payments` на `firms`.
- `CHECK`: `balance_cents >= 0`, `amount_cents > 0`, `payer_firm_id <> payee_firm_id`.
  Ещё: `firms.uuid` только в каноничной форме, ключ идемпотентности только вместе с хешем
  запроса, `api_keys.key_hash` похож на SHA-256 (открытый ключ по ошибке не сохранить).
- `id` остаются `INTEGER`, как в задании.
- Отдельных индексов на `payments` нет: ответ на повтор собираем по индексу
  `UNIQUE (bulk_payment_id, position)`.
- Сид из задания вставляет явные `id` — он не должен ломать генерацию следующих.

### Запуск
- `docker compose up` поднимает Postgres, один раз применяет миграции, создаёт демо-данные
  и стартует API.
  Миграции — отдельный шаг, а не старт приложения: инстансов несколько.
- Сид трёх фирм и демо-ключей — отдельная команда, compose вызывает её сам. Повторный
  запуск не сбрасывает балансы.
- GitHub Actions на каждый push: `ruff`, `pyright`, `mypy`, `pytest`.

### Логирование
Одна строка на запрос: исход, `error_code`, UUID плательщика, число платежей, общая сумма.
Описания платежей и ключи не логируем.

---

## Зафиксированные решения
- **Python 3.14** (стабильная ветка; закреплена в `.python-version` и
  `requires-python = ">=3.14,<3.15"`).
- **Стек:** FastAPI, Pydantic v2, PostgreSQL 17, SQLAlchemy 2.1 **sync** (`psycopg` 3),
  Alembic, pytest + testcontainers. Предпочитаем общепринятые библиотеки.
- **Тулинг:** `uv` — единственный способ ставить зависимости и запускать что угодно
  (`uv run ...`); `ruff` — линтер и форматтер; `pyright` (strict) и `mypy` (strict) —
  типы; `pytest` — тесты. Настройки — в `pyproject.toml`, версии — в `uv.lock`.
- **Тесты обязательны.** Код без тестов не считается готовым: любая новая логика
  или исправление идёт вместе с тестом в той же правке.
- **JSON — snake_case.**
- Запуск окружения — `docker compose up`.

---

## Язык и стиль общения
- Всегда отвечай на русском языке.
- Объяснения давай на русском.
- Комментарии в коде, докстринги, сообщения коммитов, README — только на английском.
- Названия переменных, функций и классов — на английском.
- Пиши по делу: без воды, но достаточно подробно, чтобы решение было корректным.

TA Firm Payments (2).pdf
```

</details>

<details><summary>Tool result</summary>

```
  feat/app-skeleton
* feat/database-schema
  main
* a6a7a98 docs: record the schema constraints
* a9f6dcc feat: add the database schema and its migration
*   280fd7a Merge branch 'feat/app-skeleton'
|\  
| * 09e49dd docs: require ending the transaction before returning and refine the data rules
| * 6a184bf fix: return 422 for every unparsable body and keep non-standard statuses
| * 932765e test: disable the flaky testcontainers cleanup container
| *   1c05aa5 Merge branch 'main' into feat/app-skeleton
| |\  
| * | 290acf8 docs: record threading and connection pool rules
| * | ba533a6 feat: add app factory, settings and database sessions
| * | 9a2f49f feat: add a uniform error response
* | | 06100f8 docs: define how AI session logs are exported
| |/  
|/|   
* | c98b5c5 docs: record the final design decisions
|/  

a6a7a98 docs: record the schema constraints
a9f6dcc feat: add the database schema and its migration
 CLAUDE.md                                         |   5 +-
 migrations/env.py                                 |  24 +++++
 migrations/script.py.mako                         |  21 +++++
 migrations/versions/0001_create_payment_tables.py | 107 ++++++++++++++++++++++
 pyproject.toml                                    |   8 +-
 src/tax_dom/auth/__init__.py                      |   0
 src/tax_dom/auth/orm.py                           |  18 ++++
 src/tax_dom/payments/__init__.py                  |   0
 src/tax_dom/payments/infra/__init__.py            |   0
 src/tax_dom/payments/infra/orm.py                 |  72 +++++++++++++++
 src/tax_dom/shared/db.py                          |  17 +++-
 tests/conftest.py                                 |  33 ++++++-
 tests/payments/__init__.py                        |   0
 tests/payments/test_schema.py                     | 105 +++++++++++++++++++++
 tests/test_migrations.py                          |  41 +++++++++
 uv.lock                                           |  71 ++++++++++++++
 16 files changed, 515 insertions(+), 7 deletions(-)
diff --git a/CLAUDE.md b/CLAUDE.md
index 69e17cb..8562bdd 100644
--- a/CLAUDE.md
+++ b/CLAUDE.md
@@ -130,6 +130,9 @@ Python 3.14, `uv`, src-layout (`src/tax_dom/`). Модульная гексаг
 - `BIGINT` вместо `INTEGER` для центов: 32 бита кончаются примерно на $21,5 млн.
 - `NOT NULL` везде, `UNIQUE (firms.uuid)`, FK из `payments` на `firms`.
 - `CHECK`: `balance_cents >= 0`, `amount_cents > 0`, `payer_firm_id <> payee_firm_id`.
+  Ещё: `firms.uuid` только в каноничной форме, ключ идемпотентности только вместе с хешем
+  запроса, `api_keys.key_hash` похож на SHA-256 (открытый ключ по ошибке не сохранить).
+- `id` остаются `INTEGER`, как в задании.
 - Отдельных индексов на `payments` нет: ответ на повтор собираем по индексу
   `UNIQUE (bulk_payment_id, position)`.
 - Сид из задания вставляет явные `id` — он не должен ломать генерацию следующих.
@@ -344,7 +347,7 @@ tests/                      # mirrors src/tax_dom
 
 ---
 
-## Работа с БД (SQLAlchemy 2.0 + Alembic)
+## Работа с БД (SQLAlchemy 2.1 + Alembic)
 - Стиль 2.0: `Mapped[...]`, `mapped_column`, `select()`/`update()`. Legacy
   `session.query()` не используем.
 - **Синхронный стек:** `create_engine` + `psycopg` 3, `Session`,
diff --git a/migrations/env.py b/migrations/env.py
new file mode 100644
index 0000000..1cb1587
--- /dev/null
+++ b/migrations/env.py
@@ -0,0 +1,24 @@
+"""Alembic entry point; online migrations only."""
+
+from alembic import context
+from sqlalchemy import NullPool, create_engine
+
+# Imported for their side effect: they register the tables in Base.metadata.
+import tax_dom.auth.orm  # pyright: ignore[reportUnusedImport]
+import tax_dom.payments.infra.orm  # noqa: F401  # pyright: ignore[reportUnusedImport]
+from tax_dom.shared.db import Base
+from tax_dom.shared.settings import get_settings
+
+
+def run_migrations() -> None:
+    # Tests pass the URL explicitly. The engine is separate from the application one, whose
+    # statement timeout is too short for migrations.
+    url: str = context.config.attributes.get("database_url") or str(get_settings().database_url)
+    engine = create_engine(url, poolclass=NullPool)
+    with engine.connect() as connection:
+        context.configure(connection=connection, target_metadata=Base.metadata)
+        with context.begin_transaction():
+            context.run_migrations()
+
+
+run_migrations()
diff --git a/migrations/script.py.mako b/migrations/script.py.mako
new file mode 100644
index 0000000..284df89
--- /dev/null
+++ b/migrations/script.py.mako
@@ -0,0 +1,21 @@
+"""${message}
+
+Revision ID: ${up_revision}
+Revises: ${down_revision | comma,n}
+"""
+
+import sqlalchemy as sa
+from alembic import op
+${imports if imports else ""}
+revision: str = ${repr(up_revision)}
+down_revision: str | None = ${repr(down_revision)}
+branch_labels: str | None = ${repr(branch_labels)}
+depends_on: str | None = ${repr(depends_on)}
+
+
+def upgrade() -> None:
+    ${upgrades if upgrades else "pass"}
+
+
+def downgrade() -> None:
+    ${downgrades if downgrades else "pass"}
diff --git a/migrations/versions/0001_create_payment_tables.py b/migrations/versions/0001_create_payment_tables.py
new file mode 100644
index 0000000..fb61484
--- /dev/null
+++ b/migrations/versions/0001_create_payment_tables.py
@@ -0,0 +1,107 @@
+"""create payment tables
+
+Revision ID: 0001
+Revises:
+"""
+
+import sqlalchemy as sa
+from alembic import op
+
+revision: str = "0001"
+down_revision: str | None = None
+branch_labels: str | None = None
+depends_on: str | None = None
+
+
+def upgrade() -> None:
+    op.create_table(
+        "firms",
+        sa.Column("id", sa.Integer(), sa.Identity(always=False), nullable=False),
+        sa.Column("name", sa.Text(), nullable=False),
+        sa.Column("balance_cents", sa.BigInteger(), nullable=False),
+        sa.Column("uuid", sa.Text(), nullable=False),
+        sa.CheckConstraint(
+            "uuid ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'",
+            name=op.f("ck_firms_uuid_canonical"),
+        ),
+        sa.CheckConstraint("balance_cents >= 0", name=op.f("ck_firms_balance_not_negative")),
+        sa.PrimaryKeyConstraint("id", name=op.f("pk_firms")),
+        sa.UniqueConstraint("uuid", name=op.f("uq_firms_uuid")),
+    )
+    op.create_table(
+        "api_keys",
+        sa.Column("id", sa.Integer(), sa.Identity(always=False), nullable=False),
+        sa.Column("firm_id", sa.Integer(), nullable=False),
+        sa.Column("key_hash", sa.Text(), nullable=False),
+        sa.CheckConstraint(
+            "key_hash ~ '^[0-9a-f]{64}$'", name=op.f("ck_api_keys_key_hash_is_sha256")
+        ),
+        sa.ForeignKeyConstraint(["firm_id"], ["firms.id"], name=op.f("fk_api_keys_firm_id_firms")),
+        sa.PrimaryKeyConstraint("id", name=op.f("pk_api_keys")),
+        sa.UniqueConstraint("key_hash", name=op.f("uq_api_keys_key_hash")),
+    )
+    op.create_table(
+        "bulk_payments",
+        sa.Column("id", sa.Integer(), sa.Identity(always=False), nullable=False),
+        sa.Column("payer_firm_id", sa.Integer(), nullable=False),
+        sa.Column("total_cents", sa.BigInteger(), nullable=False),
+        sa.Column(
+            "created_at",
+            sa.DateTime(timezone=True),
+            server_default=sa.text("now()"),
+            nullable=False,
+        ),
+        sa.Column("idempotency_key", sa.Text(), nullable=True),
+        sa.Column("request_hash", sa.Text(), nullable=True),
+        sa.CheckConstraint(
+            "(idempotency_key IS NULL) = (request_hash IS NULL)",
+            name=op.f("ck_bulk_payments_key_with_request_hash"),
+        ),
+        sa.CheckConstraint("total_cents > 0", name=op.f("ck_bulk_payments_total_positive")),
+        sa.ForeignKeyConstraint(
+            ["payer_firm_id"], ["firms.id"], name=op.f("fk_bulk_payments_payer_firm_id_firms")
+        ),
+        sa.PrimaryKeyConstraint("id", name=op.f("pk_bulk_payments")),
+        sa.UniqueConstraint(
+            "payer_firm_id",
+            "idempotency_key",
+            name=op.f("uq_bulk_payments_payer_firm_id_idempotency_key"),
+        ),
+    )
+    op.create_table(
+        "payments",
+        sa.Column("id", sa.Integer(), sa.Identity(always=False), nullable=False),
+        sa.Column("bulk_payment_id", sa.Integer(), nullable=False),
+        sa.Column("position", sa.Integer(), nullable=False),
+        sa.Column("payer_firm_id", sa.Integer(), nullable=False),
+        sa.Column("payee_firm_id", sa.Integer(), nullable=False),
+        sa.Column("amount_cents", sa.BigInteger(), nullable=False),
+        sa.Column("description", sa.Text(), nullable=False),
+        sa.CheckConstraint("amount_cents > 0", name=op.f("ck_payments_amount_positive")),
+        sa.CheckConstraint(
+            "payer_firm_id <> payee_firm_id", name=op.f("ck_payments_payer_is_not_payee")
+        ),
+        sa.CheckConstraint("position >= 0", name=op.f("ck_payments_position_not_negative")),
+        sa.ForeignKeyConstraint(
+            ["bulk_payment_id"],
+            ["bulk_payments.id"],
+            name=op.f("fk_payments_bulk_payment_id_bulk_payments"),
+        ),
+        sa.ForeignKeyConstraint(
+            ["payee_firm_id"], ["firms.id"], name=op.f("fk_payments_payee_firm_id_firms")
+        ),
+        sa.ForeignKeyConstraint(
+            ["payer_firm_id"], ["firms.id"], name=op.f("fk_payments_payer_firm_id_firms")
+        ),
+        sa.PrimaryKeyConstraint("id", name=op.f("pk_payments")),
+        sa.UniqueConstraint(
+            "bulk_payment_id", "position", name=op.f("uq_payments_bulk_payment_id_position")
+        ),
+    )
+
+
+def downgrade() -> None:
+    op.drop_table("payments")
+    op.drop_table("bulk_payments")
+    op.drop_table("api_keys")
+    op.drop_table("firms")
diff --git a/pyproject.toml b/pyproject.toml
index 10e9ba0..964bfb4 100644
--- a/pyproject.toml
+++ b/pyproject.toml
@@ -8,6 +8,7 @@ authors = [
 ]
 requires-python = ">=3.14,<3.15"
 dependencies = [
+    "alembic>=1.20.1",
     "fastapi>=0.168.4",
     "psycopg[binary]>=3.3.10",
     "pydantic-settings>=2.16.4",
@@ -39,14 +40,17 @@ select = ["E", "W", "F", "I", "B", "UP", "SIM", "RUF", "ASYNC", "PT", "N"]
 
 [tool.pyright]
 pythonVersion = "3.14"
-include = ["src", "tests"]
+include = ["src", "tests", "migrations"]
 typeCheckingMode = "strict"
 
 [tool.mypy]
 python_version = "3.14"
 strict = true
-files = ["src", "tests"]
+files = ["src", "tests", "migrations"]
 
 [tool.pytest.ini_options]
 testpaths = ["tests"]
 addopts = "-ra --strict-markers"
+
+[tool.alembic]
+script_location = "%(here)s/migrations"
diff --git a/src/tax_dom/auth/__init__.py b/src/tax_dom/auth/__init__.py
new file mode 100644
index 0000000..e69de29
diff --git a/src/tax_dom/auth/orm.py b/src/tax_dom/auth/orm.py
new file mode 100644
index 0000000..4ae36f6
--- /dev/null
+++ b/src/tax_dom/auth/orm.py
@@ -0,0 +1,18 @@
+from sqlalchemy import CheckConstraint, ForeignKey, Identity, Text
+from sqlalchemy.orm import Mapped, mapped_column
+
+from tax_dom.shared.db import Base
+
+
+class ApiKeyRow(Base):
+    """An API key of a firm; a firm may have several, which allows rotation."""
+
+    __tablename__ = "api_keys"
+    __table_args__ = (
+        # Rejects a plain key stored by mistake.
+        CheckConstraint("key_hash ~ '^[0-9a-f]{64}$'", name="key_hash_is_sha256"),
+    )
+
+    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
+    firm_id: Mapped[int] = mapped_column(ForeignKey("firms.id"))
+    key_hash: Mapped[str] = mapped_column(Text, unique=True)
diff --git a/src/tax_dom/payments/__init__.py b/src/tax_dom/payments/__init__.py
new file mode 100644
index 0000000..e69de29
diff --git a/src/tax_dom/payments/infra/__init__.py b/src/tax_dom/payments/infra/__init__.py
new file mode 100644
index 0000000..e69de29
diff --git a/src/tax_dom/payments/infra/orm.py b/src/tax_dom/payments/infra/orm.py
new file mode 100644
index 0000000..2a35aa2
--- /dev/null
+++ b/src/tax_dom/payments/infra/orm.py
@@ -0,0 +1,72 @@
+from datetime import datetime
+
+from sqlalchemy import (
+    BigInteger,
+    CheckConstraint,
+    DateTime,
+    ForeignKey,
+    Identity,
+    Text,
+    UniqueConstraint,
+    func,
+)
+from sqlalchemy.orm import Mapped, mapped_column
+
+from tax_dom.shared.db import Base
+
+
+class FirmRow(Base):
+    __tablename__ = "firms"
+    __table_args__ = (
+        CheckConstraint("balance_cents >= 0", name="balance_not_negative"),
+        # Requests are looked up by the canonical form, so any other spelling is unreachable.
+        CheckConstraint(
+            "uuid ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'",
+            name="uuid_canonical",
+        ),
+    )
+
+    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
+    name: Mapped[str] = mapped_column(Text)
+    balance_cents: Mapped[int] = mapped_column(BigInteger)
+    uuid: Mapped[str] = mapped_column(Text, unique=True)
+
+
+class BulkPaymentRow(Base):
+    """One applied request; denied requests are not stored."""
+
+    __tablename__ = "bulk_payments"
+    __table_args__ = (
+        # NULL keys are distinct, so requests without a key never conflict.
+        UniqueConstraint("payer_firm_id", "idempotency_key"),
+        CheckConstraint("total_cents > 0", name="total_positive"),
+        CheckConstraint(
+            "(idempotency_key IS NULL) = (request_hash IS NULL)", name="key_with_request_hash"
+        ),
+    )
+
+    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
+    payer_firm_id: Mapped[int] = mapped_column(ForeignKey("firms.id"))
+    total_cents: Mapped[int] = mapped_column(BigInteger)
+    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
+    idempotency_key: Mapped[str | None] = mapped_column(Text)
+    request_hash: Mapped[str | None] = mapped_column(Text)
+
+
+class PaymentRow(Base):
+    __tablename__ = "payments"
+    __table_args__ = (
+        # Keeps the order of the request and serves as the index for reading it back.
+        UniqueConstraint("bulk_payment_id", "position"),
+        CheckConstraint("amount_cents > 0", name="amount_positive"),
+        CheckConstraint("payer_firm_id <> payee_firm_id", name="payer_is_not_payee"),
+        CheckConstraint("position >= 0", name="position_not_negative"),
+    )
+
+    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
+    bulk_payment_id: Mapped[int] = mapped_column(ForeignKey("bulk_payments.id"))
+    position: Mapped[int]
+    payer_firm_id: Mapped[int] = mapped_column(ForeignKey("firms.id"))
+    payee_firm_id: Mapped[int] = mapped_column(ForeignKey("firms.id"))
+    amount_cents: Mapped[int] = mapped_column(BigInteger)
+    description: Mapped[str] = mapped_column(Text)
diff --git a/src/tax_dom/shared/db.py b/src/tax_dom/shared/db.py
index 410aa2d..aa21710 100644
--- a/src/tax_dom/shared/db.py
+++ b/src/tax_dom/shared/db.py
@@ -1,8 +1,23 @@
-from sqlalchemy import Engine, create_engine
+from sqlalchemy import Engine, MetaData, create_engine
+from sqlalchemy.orm import DeclarativeBase
 
 from tax_dom.shared.settings import Settings
 
 
+class Base(DeclarativeBase):
+    """Base of all ORM rows; explicit constraint names keep migrations reversible."""
+
+    metadata = MetaData(
+        naming_convention={
+            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
+            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
+            "ck": "ck_%(table_name)s_%(constraint_name)s",
+            "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
+            "pk": "pk_%(table_name)s",
+        }
+    )
+
+
 def build_engine(settings: Settings) -> Engine:
     """Create the process-wide engine; timeouts apply to every connection it opens."""
     server_options = {
diff --git a/tests/conftest.py b/tests/conftest.py
index 9a357ef..539fd5f 100644
--- a/tests/conftest.py
+++ b/tests/conftest.py
@@ -1,22 +1,49 @@
 from collections.abc import Iterator
+from pathlib import Path
 
 import pytest
+from alembic import command
+from alembic.config import Config
+from sqlalchemy import Connection, NullPool, create_engine
 from testcontainers.community.postgres import PostgresContainer
 from testcontainers.core.config import testcontainers_config
 
 from tax_dom.shared.settings import Settings
 
+PYPROJECT = Path(__file__).parent.parent / "pyproject.toml"
+
 # The cleanup container (Ryuk) fails at random: testcontainers may ask for its port before Docker
 # has published it. The fixture below removes the database itself; only a killed run leaks it.
 testcontainers_config.ryuk_disabled = True
 
 
+def build_alembic_config(database_url: str) -> Config:
+    config = Config(toml_file=PYPROJECT)
+    config.attributes["database_url"] = database_url
+    return config
+
+
 @pytest.fixture(scope="session")
-def database_url() -> Iterator[str]:
-    with PostgresContainer("postgres:17-alpine", driver="psycopg") as postgres:
-        yield postgres.get_connection_url()
+def postgres() -> Iterator[PostgresContainer]:
+    with PostgresContainer("postgres:17-alpine", driver="psycopg") as container:
+        yield container
+
+
+@pytest.fixture(scope="session")
+def database_url(postgres: PostgresContainer) -> str:
+    """URL of the shared test database, migrated to the latest revision."""
+    url = postgres.get_connection_url()
+    command.upgrade(build_alembic_config(url), "head")
+    return url
 
 
 @pytest.fixture
 def settings(database_url: str) -> Settings:
     return Settings.model_validate({"database_url": database_url})
+
+
+@pytest.fixture
+def connection(database_url: str) -> Iterator[Connection]:
+    """A connection whose changes are rolled back after the test."""
+    with create_engine(database_url, poolclass=NullPool).connect() as connection:
+        yield connection
diff --git a/tests/payments/__init__.py b/tests/payments/__init__.py
new file mode 100644
index 0000000..e69de29
diff --git a/tests/payments/test_schema.py b/tests/payments/test_schema.py
new file mode 100644
index 0000000..93fded5
--- /dev/null
+++ b/tests/payments/test_schema.py
@@ -0,0 +1,105 @@
+"""The constraints are the last line of defence, and autogenerate does not compare CHECKs."""
+
+import pytest
+from sqlalchemy import Connection, text
+from sqlalchemy.exc import IntegrityError
+
+PAYER_UUID = "3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41"
+PAYEE_UUID = "8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10"
+# Explicit ids do not advance the identity sequence: stay clear of the generated ones.
+BULK_PAYMENT_ID = 1_000_000
+
+
+@pytest.fixture
+def db(connection: Connection) -> Connection:
+    """Two firms (1 pays, 2 receives) and one applied bulk payment with an idempotency key."""
+    connection.execute(
+        text(
+            "INSERT INTO firms (id, name, balance_cents, uuid) "
+            "VALUES (1, 'Payer', 1000, :payer), (2, 'Payee', 0, :payee)"
+        ),
+        {"payer": PAYER_UUID, "payee": PAYEE_UUID},
+    )
+    connection.execute(
+        text(
+            "INSERT INTO bulk_payments "
+            "(id, payer_firm_id, total_cents, idempotency_key, request_hash) "
+            "VALUES (:id, 1, 100, 'key', 'hash')"
+        ),
+        {"id": BULK_PAYMENT_ID},
+    )
+    connection.execute(
+        text(
+            "INSERT INTO payments (bulk_payment_id, position, payer_firm_id, payee_firm_id, "
+            "amount_cents, description) VALUES (:id, 0, 1, 2, 100, '')"
+        ),
+        {"id": BULK_PAYMENT_ID},
+    )
+    return connection
+
+
+@pytest.mark.parametrize(
+    ("statement", "constraint"),
+    [
+        (
+            "UPDATE firms SET balance_cents = -1 WHERE id = 1",
+            "ck_firms_balance_not_negative",
+        ),
+        ("UPDATE firms SET uuid = upper(uuid) WHERE id = 1", "ck_firms_uuid_canonical"),
+        (
+            "UPDATE firms SET uuid = (SELECT uuid FROM firms WHERE id = 2) WHERE id = 1",
+            "uq_firms_uuid",
+        ),
+        ("UPDATE bulk_payments SET total_cents = 0", "ck_bulk_payments_total_positive"),
+        (
+            "UPDATE bulk_payments SET request_hash = NULL",
+            "ck_bulk_payments_key_with_request_hash",
+        ),
+        (
+            "INSERT INTO bulk_payments (payer_firm_id, total_cents, idempotency_key, request_hash) "
+            "VALUES (1, 100, 'key', 'other')",
+            "uq_bulk_payments_payer_firm_id_idempotency_key",
+        ),
+        ("UPDATE payments SET amount_cents = 0", "ck_payments_amount_positive"),
+        ("UPDATE payments SET payee_firm_id = 1", "ck_payments_payer_is_not_payee"),
+        ("UPDATE payments SET position = -1", "ck_payments_position_not_negative"),
+        ("UPDATE payments SET payee_firm_id = 999", "fk_payments_payee_firm_id_firms"),
+        (
+            "INSERT INTO payments (bulk_payment_id, position, payer_firm_id, payee_firm_id, "
+            "amount_cents, description) "
+            "SELECT bulk_payment_id, position, 1, 2, 5, '' FROM payments",
+            "uq_payments_bulk_payment_id_position",
+        ),
+        (
+            "INSERT INTO api_keys (firm_id, key_hash) VALUES (1, 'plain-key')",
+            "ck_api_keys_key_hash_is_sha256",
+        ),
+    ],
+)
+def test_broken_invariant_is_rejected_by_database(
+    db: Connection, statement: str, constraint: str
+) -> None:
+    with pytest.raises(IntegrityError, match=constraint):
+        db.execute(text(statement))
+
+
+def test_same_idempotency_key_of_another_firm_is_accepted(db: Connection) -> None:
+    db.execute(
+        text(
+            "INSERT INTO bulk_payments (payer_firm_id, total_cents, idempotency_key, request_hash) "
+            "VALUES (2, 100, 'key', 'hash')"
+        )
+    )
+
+
+def test_repeated_requests_without_idempotency_key_are_accepted(db: Connection) -> None:
+    db.execute(
+        text("INSERT INTO bulk_payments (payer_firm_id, total_cents) VALUES (1, 100), (1, 100)")
+    )
+
+
+def test_balance_above_32_bits_is_stored(db: Connection) -> None:
+    db.execute(text("UPDATE firms SET balance_cents = 5000000000 WHERE id = 1"))
+
+    balance = db.execute(text("SELECT balance_cents FROM firms WHERE id = 1")).scalar_one()
+    assert balance == 5_000_000_000
diff --git a/tests/test_migrations.py b/tests/test_migrations.py
new file mode 100644
index 0000000..a0b002e
--- /dev/null
+++ b/tests/test_migrations.py
@@ -0,0 +1,41 @@
+from collections.abc import Iterator
+
+import pytest
+from alembic import command
+from sqlalchemy import NullPool, create_engine, inspect, make_url, text
+from testcontainers.community.postgres import PostgresContainer
+
+from tests.conftest import build_alembic_config
+
+
+@pytest.fixture
+def empty_database_url(postgres: PostgresContainer) -> Iterator[str]:
+    server_url = make_url(postgres.get_connection_url())
+    server = create_engine(server_url, poolclass=NullPool, isolation_level="AUTOCOMMIT")
+    with server.connect() as connection:
+        connection.execute(text("CREATE DATABASE migration_test"))
+        yield server_url.set(database="migration_test").render_as_string(hide_password=False)
+        connection.execute(text("DROP DATABASE migration_test"))
+
+
+def test_migrated_schema_matches_orm_models(database_url: str) -> None:
+    command.check(build_alembic_config(database_url))
+
+
+def test_migrations_can_be_reverted_and_reapplied(empty_database_url: str) -> None:
+    config = build_alembic_config(empty_database_url)
+    engine = create_engine(empty_database_url, poolclass=NullPool)
+
+    command.upgrade(config, "head")
+    command.downgrade(config, "base")
+    tables_after_downgrade = inspect(engine).get_table_names()
+    command.upgrade(config, "head")
+
+    assert tables_after_downgrade == ["alembic_version"]
+    assert set(inspect(engine).get_table_names()) == {
+        "alembic_version",
+        "api_keys",
+        "bulk_payments",
+        "firms",
+        "payments",
+    }
```

</details>

## Claude · 20:07:12

Читаю схему и пример данных в задании (при расхождении прав PDF) и параллельно запускаю проверки.

### Tool call: Bash · Extract text of the challenge brief · 20:07:13

```shell
P="TA Firm Payments (2).pdf"; (command -v pdftotext >/dev/null && pdftotext -layout "$P" - ) || uv run --no-project --with pypdf python -c "
import sys,pypdf
for p in pypdf.PdfReader(sys.argv[1]).pages: print(p.extract_text())" "$P"
```

### Tool call: Bash · Run static checks and repeated test runs in parallel · 20:07:16

```shell
S=/private/tmp/claude-501/s/373267373101/scratchpad; rm -f $S/t*.txt
(uv run ruff check . && uv run ruff format --check .) >$S/c1.txt 2>&1 & uv run pyright >$S/c2.txt 2>&1 & uv run mypy >$S/c3.txt 2>&1 & uv lock --check >$S/c4.txt 2>&1 & wait
tail -n 3 $S/c[1-4].txt
run(){ for i in 1 2 3; do uv run pytest -q -p no:cacheprovider >$S/t$1$i.txt 2>&1 && echo ok || echo FAIL; done; }
(run a & run b & wait) | sort | uniq -c; tail -n 5 $S/ta1.txt
git status --short
```

### Tool call: Bash · Probe the migrated schema and the alembic CLI · 20:07:24

```shell
cat > /private/tmp/claude-501/s/373267373101/scratchpad/schema_probe.py <<'E'
import os, subprocess, sys
from testcontainers.core.config import testcontainers_config
testcontainers_config.ryuk_disabled = True
from testcontainers.community.postgres import PostgresContainer
from sqlalchemy import create_engine, text, inspect, select, insert
from sqlalchemy.orm import Session
with PostgresContainer("postgres:17-alpine", driver="psycopg") as pg:
    url=pg.get_connection_url(); env={**os.environ,"DATABASE_URL":url}
    e=create_engine(url)
    def al(*a):
        r=subprocess.run(["uv","run","alembic",*a],env=env,capture_output=True,text=True)
        print("$ alembic",*a,"rc",r.returncode,"| out",len(r.stdout),"|",(r.stderr.strip().splitlines() or [""])[-1][:200])
    al("upgrade","head","--sql"); print("tables after --sql:",inspect(e).get_table_names())
    al("upgrade","head"); al("check"); print("tables:",inspect(e).get_table_names())
    with e.begin() as c:
        c.execute(text("insert into firms(id,name,balance_cents,uuid) values (1,'a',10,'3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41'),(2,'b',0,'8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10')"))
        c.execute(text("insert into bulk_payments(id,payer_firm_id,total_cents) values (50,1,5)"))
    with e.connect() as c:
        c.execute(text("insert into payments(bulk_payment_id,position,payer_firm_id,payee_firm_id,amount_cents,description) values (50,0,2,1,5,'')"))
        print("payment with a payer other than its bulk payment: ACCEPTED"); c.rollback()
        for k in ("''","repeat('x',5000)"):
            try:
                with c.begin(): c.execute(text(f"insert into bulk_payments(payer_firm_id,total_cents,idempotency_key,request_hash) values (1,5,{k},'junk')"))
                print("idempotency key",k,"ACCEPTED")
            except Exception as x: print("key",k,type(x).__name__)
    # auth module used without payments ORM
    from tax_dom.auth.orm import ApiKeyRow
    for name,f in {"select":lambda s:s.scalars(select(ApiKeyRow)).all(),
                   "core insert":lambda s:s.execute(insert(ApiKeyRow).values(firm_id=1,key_hash="a"*64)),
                   "session.add":lambda s:(s.add(ApiKeyRow(firm_id=1,key_hash="b"*64)),s.flush())}.items():
        with Session(e) as s:
            try: f(s); print("auth only,",name,"ok")
            except Exception as x: print("auth only,",name,type(x).__name__,str(x)[:160])
E
uv run python /private/tmp/claude-501/s/373267373101/scratchpad/schema_probe.py 2>&1 | tail -30
```

<details><summary>Tool result</summary>

```
[The full text of the task description was here. Removed: it belongs to TaxDome.]
```

</details>

<details><summary>Tool result</summary>

```
==> /private/tmp/claude-501/s/373267373101/scratchpad/c1.txt <==
All checks passed!
26 files already formatted

==> /private/tmp/claude-501/s/373267373101/scratchpad/c2.txt <==
0 errors, 0 warnings, 0 informations

==> /private/tmp/claude-501/s/373267373101/scratchpad/c3.txt <==
Success: no issues found in 24 source files

==> /private/tmp/claude-501/s/373267373101/scratchpad/c4.txt <==
Resolved 50 packages in 8ms
   6 ok
..................................                                       [100%]
34 passed in 2.38s
```

</details>

<details><summary>Tool result</summary>

```
$ alembic upgrade head --sql rc 0 | out 2810 | 
tables after --sql: []
$ alembic upgrade head rc 0 | out 0 | 
$ alembic check rc 0 | out 36 | 
tables: ['alembic_version', 'firms', 'api_keys', 'bulk_payments', 'payments']
payment with a payer other than its bulk payment: ACCEPTED
idempotency key '' ACCEPTED
idempotency key repeat('x',5000) ACCEPTED
auth only, select ok
auth only, core insert ok
auth only, session.add NoReferencedTableError Foreign key associated with column 'api_keys.firm_id' could not find table 'firms' with which to generate a foreign key to target column 'id'
```

</details>

## Claude · 20:07:51

## Ревью `feat/database-schema`

**Вердикт: можно сливать, блокирующих проблем нет.** До слияния советую решить пункт 1: пока миграция не в `main`, её можно править на месте. Код я не менял.

`ruff`, `pyright`, `mypy` и `uv lock --check` чистые, `pytest` прошёл 6 раз из 6. Схему сверил с PDF: таблицы, колонки и типы совпадают, кроме отличий, записанных в `CLAUDE.md`. UUID из примера проходят новый `CHECK`.

### Советую исправить

**1. Плательщик в платеже может не совпадать с плательщиком запроса: `payments/infra/orm.py:69`**
- **Что происходит:** `payer_firm_id` хранится и в `bulk_payments`, и в `payments`, но ничто не требует, чтобы они совпадали. Я вставил платёж с плательщиком 2 в массовый платёж фирмы 1, и база его приняла.
- **Почему важно:** это нарушает инвариант 4, а `CLAUDE.md` требует закреплять инварианты в схеме. Убрать колонку из `payments` нельзя, она есть в задании.
- **Как исправить:** добавить `UNIQUE (id, payer_firm_id)` в `bulk_payments` и составной FK `(bulk_payment_id, payer_firm_id)` вместо FK по одному `bulk_payment_id`. Понадобится строка в `test_schema.py`. Цена: ещё один индекс на `bulk_payments`.

### Мелочи
**2. Ключ идемпотентности и хеш запроса: `payments/infra/orm.py:52`.** База принимает пустой ключ, ключ из 5000 символов и хеш `'junk'`, хотя `key_hash` на формат проверяется. Можно добавить `CHECK` на длину ключа 1–255 и на формат `request_hash`, если это SHA-256.

**3. `auth/orm.py` зависит от чужого импорта.** FK на `firms.id` задан строкой. Если `payments.infra.orm` не импортирован, `session.add(ApiKeyRow(...))` падает с `NoReferencedTableError`. `SELECT` и `insert()` работают, поэтому проверка ключа не пострадает. Учесть это нужно в команде сида.

**4. Документы отстают от кода.**
- В README нет отличий от схемы задания: `BIGINT`, новые таблицы и колонки, `CHECK`. По `CLAUDE.md` допущения записываются по ходу работы.
- В дереве модулей в `CLAUDE.md` не указан `auth/orm.py`.

### Учесть в следующих этапах
- **Тесты с commit:** `test_schema.py` вставляет фирмы с `id` 1 и 2 в общую тестовую базу. Если тесты API закоммитят сид с теми же `id` и не уберут его, эти тесты упадут. Нужна очистка таблиц или отдельная база.
- **Сид:** явные `id` не сдвигают счётчик, поэтому следующая вставка без `id` получит 1 и упадёт. После сида нужен `setval`.

### Что сделано хорошо
- `command.check` сверяет модели с миграцией, а `CHECK`, которые он не сравнивает, покрыты отдельными тестами.
- `downgrade` проверен полным циклом на отдельной базе.
- Миграции не используют движок приложения, поэтому `statement_timeout` в 5 секунд их не оборвёт.
- Команды `alembic upgrade head` и `alembic check` работают с одним `DATABASE_URL`.

## User · 20:12:16

исправлено и переходим к ревью следующего этапа

### Tool call: Bash · Show branch state and the schema fixes · 20:12:18

```shell
git status --short; git branch --show-current; git log --oneline --graph -15 --all; B=$(git branch --show-current); echo; git log --oneline main..$B; git diff --stat main...$B; echo "=== schema fixes since a6a7a98"; git diff a6a7a98 $B -- src/tax_dom/auth src/tax_dom/payments/infra/orm.py migrations tests/payments/test_schema.py README.md
```

### Tool call: Bash · Show the full diff of the current branch · 20:12:19

```shell
git diff main...HEAD -- . ':!uv.lock'
```

<details><summary>Tool result</summary>

```
feat/payment-domain-rules
* 529852f feat: add the rules that accept or deny a bulk payment
* b80e1e7 feat: parse and validate the bulk payment request
*   f1e8fe3 Merge branch 'feat/database-schema'
|\  
| * 2267b14 docs: explain the schema differences and record test and seed rules
| * 234b843 fix: enforce the payer of a payment and the idempotency fields in the schema
| * a6a7a98 docs: record the schema constraints
| * a9f6dcc feat: add the database schema and its migration
|/  
*   280fd7a Merge branch 'feat/app-skeleton'
|\  
| * 09e49dd docs: require ending the transaction before returning and refine the data rules
| * 6a184bf fix: return 422 for every unparsable body and keep non-standard statuses
| * 932765e test: disable the flaky testcontainers cleanup container
| *   1c05aa5 Merge branch 'main' into feat/app-skeleton
| |\  
| * | 290acf8 docs: record threading and connection pool rules
| * | ba533a6 feat: add app factory, settings and database sessions
| * | 9a2f49f feat: add a uniform error response

529852f feat: add the rules that accept or deny a bulk payment
b80e1e7 feat: parse and validate the bulk payment request
 CLAUDE.md                        |  5 +--
 src/tax_dom/payments/commands.py | 74 ++++++++++++++++++++++++++++++++++++++++
 src/tax_dom/payments/domain.py   | 70 +++++++++++++++++++++++++++++++++++++
 src/tax_dom/payments/money.py    | 26 ++++++++++++++
 tests/payments/test_commands.py  | 68 ++++++++++++++++++++++++++++++++++++
 tests/payments/test_domain.py    | 72 ++++++++++++++++++++++++++++++++++++++
 tests/payments/test_money.py     | 41 ++++++++++++++++++++++
 7 files changed, 354 insertions(+), 2 deletions(-)
=== schema fixes since a6a7a98
diff --git a/README.md b/README.md
index 299814e..f20dd02 100644
--- a/README.md
+++ b/README.md
@@ -17,6 +17,20 @@ payment is applied, or none is.
 - The same payee may appear several times in a request, as in the sample.
 - Unknown JSON fields are ignored.
 
+## Differences from the schema in the brief
+
+`firms` and `payments` keep the column names of the brief. On top of that:
+
+- **`BIGINT` for money.** A 32-bit `INTEGER` overflows at about $21.5 million, which is too low
+  for the balance of a large practice.
+- **`bulk_payments` table.** One row per applied request. It ties the payments of a request
+  together and holds the optional idempotency key.
+- **`payments.bulk_payment_id` and `payments.position`.** The request a payment belongs to and
+  its place in that request.
+- **`api_keys` table.** Only a SHA-256 hash of each key is stored.
+- **Constraints.** `NOT NULL`, `UNIQUE`, foreign keys and `CHECK`s (for example, a balance is
+  never negative) make the database the last line of defence if the code has a bug.
+
 ## Possible improvements
 
 - **Store denied requests.** They matter for support and auditing (who tried to pay whom, and
diff --git a/migrations/versions/0001_create_payment_tables.py b/migrations/versions/0001_create_payment_tables.py
index fb61484..bf47946 100644
--- a/migrations/versions/0001_create_payment_tables.py
+++ b/migrations/versions/0001_create_payment_tables.py
@@ -57,11 +57,20 @@ def upgrade() -> None:
             "(idempotency_key IS NULL) = (request_hash IS NULL)",
             name=op.f("ck_bulk_payments_key_with_request_hash"),
         ),
+        sa.CheckConstraint(
+            "char_length(idempotency_key) BETWEEN 1 AND 255",
+            name=op.f("ck_bulk_payments_idempotency_key_length"),
+        ),
+        sa.CheckConstraint(
+            "request_hash ~ '^[0-9a-f]{64}$'",
+            name=op.f("ck_bulk_payments_request_hash_is_sha256"),
+        ),
         sa.CheckConstraint("total_cents > 0", name=op.f("ck_bulk_payments_total_positive")),
         sa.ForeignKeyConstraint(
             ["payer_firm_id"], ["firms.id"], name=op.f("fk_bulk_payments_payer_firm_id_firms")
         ),
         sa.PrimaryKeyConstraint("id", name=op.f("pk_bulk_payments")),
+        sa.UniqueConstraint("id", "payer_firm_id", name=op.f("uq_bulk_payments_id_payer_firm_id")),
         sa.UniqueConstraint(
             "payer_firm_id",
             "idempotency_key",
@@ -83,9 +92,9 @@ def upgrade() -> None:
         ),
         sa.CheckConstraint("position >= 0", name=op.f("ck_payments_position_not_negative")),
         sa.ForeignKeyConstraint(
-            ["bulk_payment_id"],
-            ["bulk_payments.id"],
-            name=op.f("fk_payments_bulk_payment_id_bulk_payments"),
+            ["bulk_payment_id", "payer_firm_id"],
+            ["bulk_payments.id", "bulk_payments.payer_firm_id"],
+            name=op.f("fk_payments_bulk_payment_id_payer_firm_id_bulk_payments"),
         ),
         sa.ForeignKeyConstraint(
             ["payee_firm_id"], ["firms.id"], name=op.f("fk_payments_payee_firm_id_firms")
diff --git a/src/tax_dom/payments/infra/orm.py b/src/tax_dom/payments/infra/orm.py
index 2a35aa2..d033a18 100644
--- a/src/tax_dom/payments/infra/orm.py
+++ b/src/tax_dom/payments/infra/orm.py
@@ -5,6 +5,7 @@ from sqlalchemy import (
     CheckConstraint,
     DateTime,
     ForeignKey,
+    ForeignKeyConstraint,
     Identity,
     Text,
     UniqueConstraint,
@@ -39,10 +40,16 @@ class BulkPaymentRow(Base):
     __table_args__ = (
         # NULL keys are distinct, so requests without a key never conflict.
         UniqueConstraint("payer_firm_id", "idempotency_key"),
+        # Redundant on its own: the target of the composite foreign key in payments.
+        UniqueConstraint("id", "payer_firm_id"),
         CheckConstraint("total_cents > 0", name="total_positive"),
         CheckConstraint(
             "(idempotency_key IS NULL) = (request_hash IS NULL)", name="key_with_request_hash"
         ),
+        CheckConstraint(
+            "char_length(idempotency_key) BETWEEN 1 AND 255", name="idempotency_key_length"
+        ),
+        CheckConstraint("request_hash ~ '^[0-9a-f]{64}$'", name="request_hash_is_sha256"),
     )
 
     id: Mapped[int] = mapped_column(Identity(), primary_key=True)
@@ -58,13 +65,18 @@ class PaymentRow(Base):
     __table_args__ = (
         # Keeps the order of the request and serves as the index for reading it back.
         UniqueConstraint("bulk_payment_id", "position"),
+        # The payer of a payment is always the payer of its request.
+        ForeignKeyConstraint(
+            ["bulk_payment_id", "payer_firm_id"],
+            ["bulk_payments.id", "bulk_payments.payer_firm_id"],
+        ),
         CheckConstraint("amount_cents > 0", name="amount_positive"),
         CheckConstraint("payer_firm_id <> payee_firm_id", name="payer_is_not_payee"),
         CheckConstraint("position >= 0", name="position_not_negative"),
     )
 
     id: Mapped[int] = mapped_column(Identity(), primary_key=True)
-    bulk_payment_id: Mapped[int] = mapped_column(ForeignKey("bulk_payments.id"))
+    bulk_payment_id: Mapped[int]
     position: Mapped[int]
     payer_firm_id: Mapped[int] = mapped_column(ForeignKey("firms.id"))
     payee_firm_id: Mapped[int] = mapped_column(ForeignKey("firms.id"))
diff --git a/tests/payments/test_schema.py b/tests/payments/test_schema.py
index 93fded5..87803ec 100644
--- a/tests/payments/test_schema.py
+++ b/tests/payments/test_schema.py
@@ -24,7 +24,7 @@ def db(connection: Connection) -> Connection:
         text(
             "INSERT INTO bulk_payments "
             "(id, payer_firm_id, total_cents, idempotency_key, request_hash) "
-            "VALUES (:id, 1, 100, 'key', 'hash')"
+            "VALUES (:id, 1, 100, 'key', repeat('a', 64))"
         ),
         {"id": BULK_PAYMENT_ID},
     )
@@ -57,9 +57,25 @@ def db(connection: Connection) -> Connection:
         ),
         (
             "INSERT INTO bulk_payments (payer_firm_id, total_cents, idempotency_key, request_hash) "
-            "VALUES (1, 100, 'key', 'other')",
+            "VALUES (1, 100, 'key', repeat('b', 64))",
             "uq_bulk_payments_payer_firm_id_idempotency_key",
         ),
+        (
+            "UPDATE bulk_payments SET idempotency_key = ''",
+            "ck_bulk_payments_idempotency_key_length",
+        ),
+        (
+            "UPDATE bulk_payments SET idempotency_key = repeat('k', 256)",
+            "ck_bulk_payments_idempotency_key_length",
+        ),
+        (
+            "UPDATE bulk_payments SET request_hash = 'junk'",
+            "ck_bulk_payments_request_hash_is_sha256",
+        ),
+        (
+            "UPDATE payments SET payer_firm_id = 2, payee_firm_id = 1",
+            "fk_payments_bulk_payment_id_payer_firm_id_bulk_payments",
+        ),
         ("UPDATE payments SET amount_cents = 0", "ck_payments_amount_positive"),
         ("UPDATE payments SET payee_firm_id = 1", "ck_payments_payer_is_not_payee"),
         ("UPDATE payments SET position = -1", "ck_payments_position_not_negative"),
@@ -87,7 +103,7 @@ def test_same_idempotency_key_of_another_firm_is_accepted(db: Connection) -> Non
     db.execute(
         text(
             "INSERT INTO bulk_payments (payer_firm_id, total_cents, idempotency_key, request_hash) "
-            "VALUES (2, 100, 'key', 'hash')"
+            "VALUES (2, 100, 'key', repeat('a', 64))"
         )
     )
```

</details>

<details><summary>Tool result</summary>

````
diff --git a/CLAUDE.md b/CLAUDE.md
index fa43bac..05e8ebf 100644
--- a/CLAUDE.md
+++ b/CLAUDE.md
@@ -286,7 +286,8 @@ Python 3.14, `uv`, src-layout (`src/tax_dom/`). Модульная гексаг
 ```
 src/tax_dom/
   payments/
-    domain.py               # money parsing, firm/payment models, pure rules
+    money.py                # dollar strings <-> integer cents
+    domain.py               # Firm, Settlement, settle(): all rules of a request
     commands.py             # request body: frozen *Command models
     dto.py                  # response body: frozen *DTO models
     ports.py                # Protocols: repository, transaction boundary
@@ -325,7 +326,7 @@ tests/                      # mirrors src/tax_dom
 ### Соглашения об именах
 | Что | Имя | Где |
 |---|---|---|
-| Доменная модель | `Firm`, `Payment` | `domain.py` |
+| Доменная модель | `Firm`, `Settlement` | `domain.py` |
 | Вход команды | `CreateBulkPaymentCommand` | `commands.py` |
 | Ответ | `BulkPaymentDTO` | `dto.py` |
 | Порт | `PaymentsRepository(Protocol)` | `ports.py` |
diff --git a/src/tax_dom/payments/commands.py b/src/tax_dom/payments/commands.py
new file mode 100644
index 0000000..e71c13a
--- /dev/null
+++ b/src/tax_dom/payments/commands.py
@@ -0,0 +1,74 @@
+from typing import Annotated
+from uuid import UUID
+
+from pydantic import (
+    AfterValidator,
+    BaseModel,
+    BeforeValidator,
+    ConfigDict,
+    Field,
+    WithJsonSchema,
+)
+
+from tax_dom.payments.money import AMOUNT_PATTERN, parse_amount
+
+# Not in the brief: keeps the locks on other firms short.
+MAX_PAYMENTS = 1000
+MAX_DESCRIPTION_LENGTH = 1000
+
+
+def _storable_text(value: str) -> str:
+    """Reject what JSON can express but PostgreSQL cannot store."""
+    if "\x00" in value:
+        raise ValueError("must not contain NUL characters")
+    try:
+        value.encode()
+    except UnicodeEncodeError:
+        raise ValueError("must be valid Unicode text") from None
+    return value
+
+
+class PaymentCommand(BaseModel):
+    """One payment to one firm."""
+
+    model_config = ConfigDict(frozen=True)
+
+    # Parsed to cents once, here; the schema still documents the string the client sends.
+    amount_cents: Annotated[
+        int,
+        BeforeValidator(parse_amount),
+        WithJsonSchema(
+            {
+                "type": "string",
+                "pattern": AMOUNT_PATTERN,
+                "description": "Positive amount in US dollars with at most 2 decimal places.",
+            }
+        ),
+    ] = Field(alias="amount")
+    payee_firm_uuid: UUID
+    description: Annotated[
+        str, Field(max_length=MAX_DESCRIPTION_LENGTH), AfterValidator(_storable_text)
+    ]
+
+
+class CreateBulkPaymentCommand(BaseModel):
+    """Request body: payments of a single firm that are applied together or not at all."""
+
+    model_config = ConfigDict(
+        frozen=True,
+        json_schema_extra={
+            "example": {
+                "payer_firm_uuid": "3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41",
+                "payments": [
+                    {
+                        "amount": "1200.75",
+                        "payee_firm_uuid": "8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10",
+                        "description": "Bookkeeping cleanup, 3 clients",
+                    }
+                ],
+            }
+        },
+    )
+
+    payer_firm_uuid: UUID
+    payments: Annotated[tuple[PaymentCommand, ...], Field(min_length=1, max_length=MAX_PAYMENTS)]
diff --git a/src/tax_dom/payments/domain.py b/src/tax_dom/payments/domain.py
new file mode 100644
index 0000000..11287d3
--- /dev/null
+++ b/src/tax_dom/payments/domain.py
@@ -0,0 +1,70 @@
+"""Rules that decide whether a bulk payment is applied and how it moves money."""
+
+from collections import Counter
+from collections.abc import Iterable, Mapping
+from dataclasses import dataclass
+from enum import StrEnum
+from uuid import UUID
+
+from tax_dom.payments.commands import CreateBulkPaymentCommand
+from tax_dom.payments.money import format_amount
+from tax_dom.shared.exceptions import RequestDeniedError
+
+
+class DenialReason(StrEnum):
+    SELF_PAYMENT = "self_payment"
+    UNKNOWN_FIRM = "unknown_firm"
+    INSUFFICIENT_FUNDS = "insufficient_funds"
+
+
+@dataclass(frozen=True, slots=True)
+class Firm:
+    id: int
+    uuid: UUID
+    balance_cents: int
+
+
+@dataclass(frozen=True, slots=True)
+class Settlement:
+    """Money movement of an accepted request: the debit equals the sum of the credits."""
+
+    payer: Firm
+    total_cents: int
+    credits_cents: Mapping[UUID, int]
+
+
+def settle(command: CreateBulkPaymentCommand, firms: Iterable[Firm]) -> Settlement:
+    """Accept the request as a whole or raise ``RequestDeniedError``.
+
+    ``firms`` are the firms of the request that exist. Their rows must be locked by the caller:
+    a balance read without a lock may already be spent by another request.
+    """
+    credits_cents: Counter[UUID] = Counter()
+    for payment in command.payments:
+        credits_cents[payment.payee_firm_uuid] += payment.amount_cents
+
+    payer_uuid = command.payer_firm_uuid
+    if payer_uuid in credits_cents:
+        raise RequestDeniedError(
+            error_code=DenialReason.SELF_PAYMENT, message="A firm cannot pay itself."
+        )
+
+    firms_by_uuid = {firm.uuid: firm for firm in firms}
+    unknown = [uuid for uuid in (payer_uuid, *credits_cents) if uuid not in firms_by_uuid]
+    if unknown:
+        raise RequestDeniedError(
+            error_code=DenialReason.UNKNOWN_FIRM,
+            message="Some firms of the request do not exist.",
+            details={"firm_uuids": [str(uuid) for uuid in unknown]},
+        )
+
+    payer = firms_by_uuid[payer_uuid]
+    total_cents = credits_cents.total()
+    if payer.balance_cents < total_cents:
+        # The balance itself is left out: error bodies tend to end up in third-party logs.
+        raise RequestDeniedError(
+            error_code=DenialReason.INSUFFICIENT_FUNDS,
+            message="The balance does not cover all payments of the request.",
+            details={"required_amount": format_amount(total_cents)},
+        )
+    return Settlement(payer=payer, total_cents=total_cents, credits_cents=credits_cents)
diff --git a/src/tax_dom/payments/money.py b/src/tax_dom/payments/money.py
new file mode 100644
index 0000000..c967de8
--- /dev/null
+++ b/src/tax_dom/payments/money.py
@@ -0,0 +1,26 @@
+"""Conversion between dollar strings of the API and the integer cents used everywhere else."""
+
+import re
+from decimal import Decimal
+
+# No sign, exponent, spaces, separators or leading zeros. Twelve digits keep the total of the
+# largest request far below the BIGINT limit.
+AMOUNT_PATTERN = r"^(0|[1-9][0-9]{0,11})(\.[0-9]{1,2})?$"
+
+
+def parse_amount(value: object) -> int:
+    """Return the amount in cents; raise ``ValueError`` unless it is a positive dollar string."""
+    # fullmatch, because "$" alone would accept a trailing newline.
+    if not isinstance(value, str) or re.fullmatch(AMOUNT_PATTERN, value) is None:
+        raise ValueError(
+            "must be a string with up to 12 digits and at most 2 decimal places, like '1200.75'"
+        )
+    cents = int(Decimal(value) * 100)
+    if cents == 0:
+        raise ValueError("must be greater than zero")
+    return cents
+
+
+def format_amount(cents: int) -> str:
+    """Return the amount in dollars, always with two decimal places."""
+    return f"{Decimal(cents) / 100:.2f}"
diff --git a/tests/payments/test_commands.py b/tests/payments/test_commands.py
new file mode 100644
index 0000000..4c40fb8
--- /dev/null
+++ b/tests/payments/test_commands.py
@@ -0,0 +1,68 @@
+from typing import Any
+from uuid import UUID
+
+import pytest
+from pydantic import ValidationError
+
+from tax_dom.payments.commands import CreateBulkPaymentCommand
+
+PAYER = "3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41"
+PAYEE = "8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10"
+
+
+# Any: these are raw JSON bodies, invalid ones included.
+def body(count: int = 1, **payment: Any) -> dict[str, Any]:
+    item = {"amount": "10", "payee_firm_uuid": PAYEE, "description": "Referral fee"} | payment
+    return {"payer_firm_uuid": PAYER, "payments": [item] * count}
+
+
+def test_uuid_spelling_does_not_matter() -> None:
+    command = CreateBulkPaymentCommand.model_validate(body(payee_firm_uuid=PAYEE.upper()))
+
+    assert command.payments[0].payee_firm_uuid == UUID(PAYEE)
+
+
+def test_unknown_fields_are_ignored() -> None:
+    command = CreateBulkPaymentCommand.model_validate(body(note="x") | {"source": "app"})
+
+    assert command == CreateBulkPaymentCommand.model_validate(body())
+
+
+@pytest.mark.parametrize("count", [1, 1000])
+def test_number_of_payments_within_limit_is_accepted(count: int) -> None:
+    command = CreateBulkPaymentCommand.model_validate(body(count))
+
+    assert len(command.payments) == count
+
+
+@pytest.mark.parametrize("count", [0, 1001])
+def test_number_of_payments_outside_limit_is_rejected(count: int) -> None:
+    with pytest.raises(ValidationError):
+        CreateBulkPaymentCommand.model_validate(body(count))
+
+
+@pytest.mark.parametrize("description", ["", "x" * 1000, "Déclaration 📄"])
+def test_storable_description_is_kept_as_is(description: str) -> None:
+    command = CreateBulkPaymentCommand.model_validate(body(description=description))
+
+    assert command.payments[0].description == description
+
+
+@pytest.mark.parametrize("description", ["x" * 1001, "a\x00b", "\ud800", None, 5])
+def test_description_that_cannot_be_stored_is_rejected(description: object) -> None:
+    with pytest.raises(ValidationError):
+        CreateBulkPaymentCommand.model_validate(body(description=description))
+
+
+def test_invalid_amount_is_reported_under_its_json_name() -> None:
+    with pytest.raises(ValidationError) as error:
+        CreateBulkPaymentCommand.model_validate(body(amount=10))
+
+    assert error.value.errors()[0]["loc"] == ("payments", 0, "amount")
+
+
+def test_schema_example_is_valid_and_amount_is_documented_as_string() -> None:
+    schema = CreateBulkPaymentCommand.model_json_schema()
+
+    CreateBulkPaymentCommand.model_validate(schema["example"])
+    assert schema["$defs"]["PaymentCommand"]["properties"]["amount"]["type"] == "string"
diff --git a/tests/payments/test_domain.py b/tests/payments/test_domain.py
new file mode 100644
index 0000000..7d319cd
--- /dev/null
+++ b/tests/payments/test_domain.py
@@ -0,0 +1,72 @@
+from uuid import UUID
+
+import pytest
+
+from tax_dom.payments.commands import CreateBulkPaymentCommand
+from tax_dom.payments.domain import Firm, settle
+from tax_dom.shared.exceptions import RequestDeniedError
+
+PINECREST = Firm(1, UUID("3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41"), 5_000_000)
+LOPEZ = Firm(2, UUID("8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10"), 50_000)
+NAIR = Firm(3, UUID("e5f18b3c-2a9d-4c07-8e6b-1d4a7f9c3b25"), 200_000)
+FIRMS = (PINECREST, LOPEZ, NAIR)
+
+
+def command(payer: Firm, *payments: tuple[Firm, str]) -> CreateBulkPaymentCommand:
+    return CreateBulkPaymentCommand.model_validate(
+        {
+            "payer_firm_uuid": payer.uuid,
+            "payments": [
+                {"amount": amount, "payee_firm_uuid": payee.uuid, "description": ""}
+                for payee, amount in payments
+            ],
+        }
+    )
+
+
+def test_sample_request_adds_up_payments_to_the_same_payee() -> None:
+    request = command(PINECREST, (NAIR, "6250"), (NAIR, "5800.5"), (LOPEZ, "1200.75"))
+
+    settlement = settle(request, FIRMS)
+
+    assert settlement.payer == PINECREST
+    assert settlement.total_cents == 1_325_125
+    assert settlement.credits_cents == {NAIR.uuid: 1_205_050, LOPEZ.uuid: 120_075}
+
+
+def test_total_equal_to_balance_is_accepted() -> None:
+    settlement = settle(command(LOPEZ, (NAIR, "200"), (PINECREST, "300")), FIRMS)
+
+    assert settlement.total_cents == LOPEZ.balance_cents
+
+
+def test_total_one_cent_above_balance_is_denied_without_revealing_balance() -> None:
+    with pytest.raises(RequestDeniedError) as error:
+        settle(command(LOPEZ, (NAIR, "200"), (PINECREST, "300.01")), FIRMS)
+
+    assert error.value.error_code == "insufficient_funds"
+    assert error.value.details == {"required_amount": "500.01"}
+
+
+def test_all_unknown_firms_are_reported_once() -> None:
+    request = command(PINECREST, (NAIR, "1"), (LOPEZ, "1"), (NAIR, "1"))
+
+    with pytest.raises(RequestDeniedError) as error:
+        settle(request, [PINECREST])
+
+    assert error.value.error_code == "unknown_firm"
+    assert error.value.details == {"firm_uuids": [str(NAIR.uuid), str(LOPEZ.uuid)]}
+
+
+def test_unknown_payer_is_denied() -> None:
+    with pytest.raises(RequestDeniedError) as error:
+        settle(command(PINECREST, (NAIR, "1")), [NAIR])
+
+    assert error.value.details == {"firm_uuids": [str(PINECREST.uuid)]}
+
+
+def test_payment_to_itself_is_denied() -> None:
+    with pytest.raises(RequestDeniedError) as error:
+        settle(command(PINECREST, (NAIR, "1"), (PINECREST, "1")), FIRMS)
+
+    assert error.value.error_code == "self_payment"
diff --git a/tests/payments/test_money.py b/tests/payments/test_money.py
new file mode 100644
index 0000000..a19667e
--- /dev/null
+++ b/tests/payments/test_money.py
@@ -0,0 +1,41 @@
+import pytest
+
+from tax_dom.payments.money import format_amount, parse_amount
+
+
+@pytest.mark.parametrize(
+    ("value", "cents"),
+    [
+        ("300", 30_000),
+        ("5800.5", 580_050),
+        ("1200.75", 120_075),
+        ("0.50", 50),
+        ("0.01", 1),
+        ("999999999999.99", 99_999_999_999_999),
+        # Each of these loses a cent when computed as int(float(value) * 100).
+        ("0.29", 29),
+        ("1.15", 115),
+    ],
+)
+def test_parse_amount_valid_string_returns_exact_cents(value: str, cents: int) -> None:
+    assert parse_amount(value) == cents
+
+
+@pytest.mark.parametrize(
+    "value",
+    [
+        "", "0", "0.00", "-5", "+5", ".5", "5.", "1.234", "007", "1,000", " 5 ", "5\n",
+        "1e3", "NaN", "Infinity", "\u0665", "1000000000000", 300, 12.5, True, None,
+    ],
+)  # fmt: skip
+def test_parse_amount_invalid_value_fails(value: object) -> None:
+    with pytest.raises(ValueError, match="must be"):
+        parse_amount(value)
+
+
+@pytest.mark.parametrize(
+    ("cents", "text"),
+    [(1, "0.01"), (30_000, "300.00"), (100_000_000_000_000_000, "1" + "0" * 15 + ".00")],
+)
+def test_format_amount_returns_two_decimal_places(cents: int, text: str) -> None:
+    assert format_amount(cents) == text
````

</details>

### Tool call: Bash · Run static checks and repeated tests in parallel · 20:12:37

```shell
S=/private/tmp/claude-501/s/373267373101/scratchpad; rm -f $S/t*.txt
(uv run ruff check . && uv run ruff format --check .) >$S/c1.txt 2>&1 & uv run pyright >$S/c2.txt 2>&1 & uv run mypy >$S/c3.txt 2>&1 & uv lock --check >$S/c4.txt 2>&1 & wait
tail -n 2 $S/c[1-4].txt
run(){ for i in 1 2 3; do uv run pytest -q -p no:cacheprovider >$S/t$1$i.txt 2>&1 && echo ok || echo FAIL; done; }
(run a & run b & wait) | sort | uniq -c; tail -n 4 $S/ta1.txt
```

### Tool call: Bash · Probe request validation through FastAPI · 20:12:45

```shell
cat > /private/tmp/claude-501/s/373267373101/scratchpad/cmd_probe.py <<'E'
import json, time
from uuid import UUID, uuid4
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tax_dom.payments.commands import CreateBulkPaymentCommand
from tax_dom.payments.domain import Firm, settle
from tax_dom.shared.error_handlers import register_error_handlers
app=FastAPI(); register_error_handlers(app)
@app.post("/p", status_code=201)
def p(c: CreateBulkPaymentCommand) -> int: return sum(x.amount_cents for x in c.payments)
c=TestClient(app, raise_server_exceptions=False); H={"Content-Type":"application/json"}
A="3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41"; B="8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10"
def send(n, payer=A, payments=None, **kw):
    b={"payer_firm_uuid":payer,"payments":payments if payments is not None else [{"amount":"10","payee_firm_uuid":B,"description":"x"}|kw]}
    t=time.time(); r=c.post("/p",content=json.dumps(b),headers=H)
    print(f"{n:18}",r.status_code,len(r.content),f"{time.time()-t:.2f}s",r.text[:210])
send("ok"); send("amount int",amount=10); send("amount 0",amount="0"); send("surrogate descr",description="\ud800"); send("surrogate uuid",payee_firm_uuid="\ud800")
send("surrogate amount",amount="\ud800"); send("secret uuid",payee_firm_uuid="sk-secret-value")
for f in (B.replace("-",""),"{"+B+"}","urn:uuid:"+B): send("uuid "+f[:9],payee_firm_uuid=f)
send("uuid int",payee_firm_uuid=5); send("payments dict",payments={"a":1}); send("payments null",payments=None or "x")
send("1000 bad",payments=[{}]*1000); send("200k good",payments=[{"amount":"1","payee_firm_uuid":B,"description":""}]*200000); send("200k bad",payments=[{}]*200000)
s=c.get("/openapi.json").json()["components"]["schemas"]["PaymentCommand"]; print(json.dumps(s))
ids=[uuid4() for _ in range(1000)]
cmd=CreateBulkPaymentCommand.model_validate({"payer_firm_uuid":A,"payments":[{"amount":"999999999999.99","payee_firm_uuid":u,"description":""} for u in ids]})
firms=[Firm(0,UUID(A),2**63-1)]+[Firm(i+1,u,0) for i,u in enumerate(ids)]
t=time.perf_counter(); st=settle(cmd,firms); print("settle 1000:",round((time.perf_counter()-t)*1000,2),"ms total fits BIGINT:",st.total_cents<2**63)
print("dump:",cmd.model_dump_json()[:150])
E
uv run python /private/tmp/claude-501/s/373267373101/scratchpad/cmd_probe.py
grep -n "До транзакции" -A8 CLAUDE.md
```

<details><summary>Tool result</summary>

```
==> /private/tmp/claude-501/s/373267373101/scratchpad/c1.txt <==
All checks passed!
32 files already formatted

==> /private/tmp/claude-501/s/373267373101/scratchpad/c2.txt <==
0 errors, 0 warnings, 0 informations

==> /private/tmp/claude-501/s/373267373101/scratchpad/c3.txt <==
Success: no issues found in 30 source files

==> /private/tmp/claude-501/s/373267373101/scratchpad/c4.txt <==
Resolved 50 packages in 22ms
   6 ok
........................................................................ [ 78%]
....................                                                     [100%]
92 passed in 2.54s
```

</details>

<details><summary>Tool result</summary>

```
ok                 201 4 0.01s 1000
amount int         422 388 0.00s {"error_code":"invalid_request","message":"The request is malformed.","details":{"errors":[{"location":["body","payments",0,"amount"],"type":"value_error","message":"Value error, must be a string with up to 12 
amount 0           422 331 0.00s {"error_code":"invalid_request","message":"The request is malformed.","details":{"errors":[{"location":["body","payments",0,"amount"],"type":"value_error","message":"Value error, must be greater than zero"},{"l
surrogate descr    422 377 0.00s {"error_code":"invalid_request","message":"The request is malformed.","details":{"errors":[{"location":["body","payments",0,"description"],"type":"string_unicode","message":"Input should be a valid string, unab
surrogate uuid     422 381 0.00s {"error_code":"invalid_request","message":"The request is malformed.","details":{"errors":[{"location":["body","payments",0,"payee_firm_uuid"],"type":"string_unicode","message":"Input should be a valid string, 
surrogate amount   422 388 0.00s {"error_code":"invalid_request","message":"The request is malformed.","details":{"errors":[{"location":["body","payments",0,"amount"],"type":"value_error","message":"Value error, must be a string with up to 12 
secret uuid        422 366 0.00s {"error_code":"invalid_request","message":"The request is malformed.","details":{"errors":[{"location":["body","payments",0,"payee_firm_uuid"],"type":"uuid_parsing","message":"Input should be a valid UUID, inva
uuid 8b2e4c710     201 4 0.00s 1000
uuid {8b2e4c71     201 4 0.00s 1000
uuid urn:uuid:     201 4 0.00s 1000
uuid int           422 351 0.00s {"error_code":"invalid_request","message":"The request is malformed.","details":{"errors":[{"location":["body","payments",0,"payee_firm_uuid"],"type":"uuid_type","message":"UUID input should be a string, bytes 
payments dict      422 188 0.00s {"error_code":"invalid_request","message":"The request is malformed.","details":{"errors":[{"location":["body","payments"],"type":"tuple_type","message":"Input should be a valid tuple"}]}}
payments null      422 188 0.00s {"error_code":"invalid_request","message":"The request is malformed.","details":{"errors":[{"location":["body","payments"],"type":"tuple_type","message":"Input should be a valid tuple"}]}}
1000 bad           422 283885 0.02s {"error_code":"invalid_request","message":"The request is malformed.","details":{"errors":[{"location":["body","payments",0,"amount"],"type":"missing","message":"Field required"},{"location":["body","payments",
200k good          422 222 0.12s {"error_code":"invalid_request","message":"The request is malformed.","details":{"errors":[{"location":["body","payments"],"type":"too_long","message":"Tuple should have at most 1000 items after validation, not
200k bad           422 58266885 4.82s {"error_code":"invalid_request","message":"The request is malformed.","details":{"errors":[{"location":["body","payments",0,"amount"],"type":"missing","message":"Field required"},{"location":["body","payments",
{"properties": {"amount": {"type": "string", "pattern": "^(0|[1-9][0-9]{0,11})(\\.[0-9]{1,2})?$", "title": "Amount", "description": "Positive amount in US dollars with at most 2 decimal places."}, "payee_firm_uuid": {"type": "string", "format": "uuid", "title": "Payee Firm Uuid"}, "description": {"type": "string", "maxLength": 1000, "title": "Description"}}, "type": "object", "required": ["amount", "payee_firm_uuid", "description"], "title": "PaymentCommand", "description": "One payment to one firm."}
settle 1000: 0.36 ms total fits BIGINT: True
dump: {"payer_firm_uuid":"3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41","payments":[{"amount_cents":99999999999999,"payee_firm_uuid":"efb85d6e-8bff-4021-901f-7e663d
99:1. До транзакции: валидация, перевод в центы, подсчёт итога и сумм по получателям.
100-2. Одним запросом заблокировать плательщика и **всех** получателей:
101-   `SELECT ... ORDER BY id FOR UPDATE`.
102-3. По заблокированным данным: повтор по ключу идемпотентности, все ли фирмы найдены,
103-   хватает ли средств.
104-4. Обновить балансы, вставить `bulk_payments` и одним `INSERT` платежи, commit.
105-
106-- Единый порядок `ORDER BY id` исключает дедлоки между такими запросами (A→B и B→A).
107-  Любой новый код, меняющий `firms`, обязан брать блокировки в том же порядке.
```

</details>

### Tool call: Bash · Verify the oversized list fix and the surrogate branch · 20:13:13

```shell
cat > /private/tmp/claude-501/s/373267373101/scratchpad/fix_probe.py <<'E'
import json, time
from typing import Annotated
from pydantic import BaseModel, BeforeValidator, Field, AfterValidator, TypeAdapter, ValidationError
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tax_dom.payments.commands import PaymentCommand, CreateBulkPaymentCommand, MAX_PAYMENTS
from tax_dom.shared.error_handlers import register_error_handlers
def cap(v: object) -> object:
    if isinstance(v, list) and len(v) > MAX_PAYMENTS: raise ValueError(f"must contain at most {MAX_PAYMENTS} payments")
    return v
class Capped(BaseModel):
    payments: Annotated[tuple[PaymentCommand, ...], Field(min_length=1, max_length=MAX_PAYMENTS), BeforeValidator(cap)]
app=FastAPI(); register_error_handlers(app)
@app.post("/now")
def now(c: CreateBulkPaymentCommand) -> int: return 1
@app.post("/capped")
def capped(c: Capped) -> int: return 1
c=TestClient(app)
for n in (20_000, 200_000):
    raw=json.dumps({"payments":[{}]*n})
    for p in ("/now","/capped"):
        t=time.time(); r=c.post(p,content=raw,headers={"Content-Type":"application/json"}); print(p,n,"body",len(raw),"->",r.status_code,len(r.content),"bytes",round(time.time()-t,2),"s")
print(Capped.model_json_schema()["properties"]["payments"])
seen=[]
def spy(v): seen.append(repr(v)); return v
for name,t in {"str":Annotated[str,AfterValidator(spy)],"str+max_length":Annotated[str,Field(max_length=1000),AfterValidator(spy)]}.items():
    seen.clear()
    try: TypeAdapter(t).validate_python("\ud800"); out="accepted"
    except ValidationError as e: out=e.errors()[0]["type"]
    print(name,out,"validator reached:",bool(seen))
E
uv run python /private/tmp/claude-501/s/373267373101/scratchpad/fix_probe.py; git status --short
```

<details><summary>Tool result</summary>

```
/now 20000 body 80014 -> 422 5766969 bytes 0.33 s
/capped 20000 body 80014 -> 422 207 bytes 0.0 s
/now 200000 body 800014 -> 422 58266969 bytes 4.85 s
/capped 200000 body 800014 -> 422 207 bytes 0.01 s
{'items': {'$ref': '#/$defs/PaymentCommand'}, 'maxItems': 1000, 'minItems': 1, 'title': 'Payments', 'type': 'array'}
str accepted validator reached: True
str+max_length string_unicode validator reached: False
```

</details>

## Claude · 20:13:29

## Ревью `feat/payment-domain-rules`

**Вердикт: перед слиянием исправить пункт 1, остальное мелочи.** Правила расчёта денег корректны. Код я не менял.

`ruff`, `pyright`, `mypy` и `uv lock --check` чистые, `pytest` прошёл 6 раз из 6 (92 теста). Правки по прошлому этапу проверил: составной FK, `CHECK` на ключ и хеш и раздел в README на месте, замечаний нет.

### Исправить до слияния

**1. Небольшой запрос вызывает огромный ответ: `payments/commands.py:74`**
- **Причина:** если элементы списка некорректны, Pydantic собирает ошибки по всем, а не останавливается на 1000. Обработчик возвращает их целиком.
- **Проверка:** отправил список из пустых объектов `{}`:

| Элементов | Тело запроса | Ответ сейчас | С проверкой длины |
|---|---|---|---|
| 20 000 | 80 КБ | 5,8 МБ, 0,33 с | 207 байт |
| 200 000 | 800 КБ | **58 МБ, 4,85 с** | 207 байт, 0,01 с |

- **Почему важно:** один такой запрос надолго занимает воркер и мешает остальным.
- **Как исправить:** добавить на `payments` `BeforeValidator`, который проверяет длину сырого списка до разбора элементов. Я проверил этот вариант: `maxItems` в OpenAPI сохраняется. Нужен тест: 1001 некорректный элемент даёт одну ошибку.

### Мелочи
**2. Лишняя ветка в `_storable_text`: `commands.py:24`.** Для `description` блок `except UnicodeEncodeError` не выполняется: из-за `max_length` Pydantic сам отклоняет суррогаты с типом `string_unicode`, и до валидатора они не доходят. Ветку можно убрать, тест на `"\ud800"` уже есть и защитит от регрессии. Если оставляете её как страховку, поясните это в комментарии.

**3. `CLAUDE.md:99` расходится с кодом.** Там сказано, что суммы считаются до транзакции, а `settle()` считает их под блокировкой. Код менять не нужно: на 1000 платежей уходит 0,36 мс, а все правила собраны в одной функции. Достаточно поправить текст.

**4. В README нет новых ограничений.** Не описаны максимум 12 цифр в сумме и 1000 символов в `description`. В задании их нет, значит, это наши допущения.

### Учесть в следующих этапах
- **Порядок проверок:** повтор по ключу идемпотентности нужно искать до `settle()`. Иначе повтор успешного запроса может получить `insufficient_funds`, потому что деньги уже списаны.
- **Хеш запроса:** считать его по разобранной команде, а не по телу. Тогда `"300"` и `"300.00"`, как и разные записи UUID, дадут одинаковый хеш.

### Что сделано хорошо
- Сумма разбирается один раз на границе, `float` нигде не используется. Перевод строки в конце (`"5\n"`) и неанглийские цифры отклоняются.
- 1000 максимальных платежей помещаются в `BIGINT`, проверил.
- `settle()` — чистая функция. Пример из задания, равенство балансу и нехватка одного цента покрыты тестами.
- В ошибке указано имя поля из JSON (`amount`), а баланс при отказе не раскрывается.

## User · 20:17:10

Если я выполню команду clear, оно же не очистится в файле на диске?

## Claude · 20:17:13

Нет, не очистится. `/clear` сбрасывает только контекст текущего разговора, а файл сессии на диске остаётся как есть. После команды начнётся новая сессия с новым ID и отдельным `.jsonl` в той же папке. К старой можно вернуться через `/resume`.

Для сдачи логов важны два момента:

1. **Новую сессию нужно дописать в список в `CLAUDE.md`.** Текущая (`6ac55f0e-8fdf-45ba-851a-b5c7d83aeb79.jsonl`) там уже есть, а следующая появится под другим ID. Если продолжите ревью после `/clear`, попросите меня добавить её.
2. **Старые логи удаляются автоматически.** По умолчанию Claude Code хранит сессии около 30 дней, за это отвечает параметр `cleanupPeriodDays` в `~/.claude/settings.json`. Если сдача может затянуться, увеличьте его или заранее сделайте копию файлов вне репозитория.

После `/clear` я не буду помнить это ревью. Замечания по `feat/payment-domain-rules` останутся только в логе, поэтому сначала передайте их в сессию, где идёт разработка.
