@echo off
setlocal enabledelayedexpansion
chcp 65001 >nul

set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
cd /d "%ROOT%"

echo ============================================================
echo   CKPA - KHOI CHAY TOAN BO DU AN - DB, REDIS, BE, FE
echo ============================================================
echo.

REM ------------------------------------------------------------
REM 1. KIEM TRA CONG CU NEN VA PYTHON VENV
REM ------------------------------------------------------------
echo [1/5] Kiem tra Python, Node/NPM, Docker, Curl va .env...

set "PY_BIN=python"
if exist "%ROOT%\backend\.venv\Scripts\python.exe" (
    set "PY_BIN=%ROOT%\backend\.venv\Scripts\python.exe"
)

where "%PY_BIN%" >nul 2>&1
if errorlevel 1 (
    if not exist "!PY_BIN!" (
        echo   [FAIL] Khong tim thay Python trong PATH hoac backend\.venv.
        exit /b 1
    )
)
for /f "delims=" %%V in ('"!PY_BIN!" --version 2^>^&1') do echo   [OK]   %%V (!PY_BIN!)

where node >nul 2>&1
if errorlevel 1 (
    echo   [FAIL] Khong tim thay Node.js trong PATH.
    exit /b 1
)
for /f "delims=" %%V in ('node --version 2^>^&1') do echo   [OK]   Node %%V

where npm >nul 2>&1
if errorlevel 1 (
    echo   [FAIL] Khong tim thay npm trong PATH.
    exit /b 1
)
for /f "delims=" %%V in ('cmd /c npm --version 2^>^&1') do echo   [OK]   npm %%V

where docker >nul 2>&1
if errorlevel 1 (
    echo   [FAIL] Khong tim thay Docker trong PATH.
    exit /b 1
)
for /f "delims=" %%V in ('docker --version 2^>^&1') do echo   [OK]   %%V

where curl.exe >nul 2>&1
if errorlevel 1 (
    echo   [FAIL] Khong tim thay curl.exe trong PATH.
    exit /b 1
)
echo   [OK]   curl.exe san sang
echo.

REM ------------------------------------------------------------
REM 2. CHUAN BI THU VIEN BACKEND VA FRONTEND
REM ------------------------------------------------------------
echo [2/5] Kiem tra va chuan bi thu vien Backend va Frontend...

"!PY_BIN!" -c "import fastapi, uvicorn, sqlalchemy, asyncpg, alembic, redis, httpx, pytest" >nul 2>&1
if errorlevel 1 (
    echo   [WARN] Thieu thu vien Python. Dang cai dat backend[dev]...
    pushd "%ROOT%\backend"
    "!PY_BIN!" -m pip install -e ".[dev]"
    if errorlevel 1 (
        popd
        echo   [FAIL] Cai dat thu vien backend that bai.
        exit /b 1
    )
    popd
    echo   [OK]   Da cai dat xong thu vien backend.
) else (
    echo   [OK]   Thu vien backend da day du.
)

if not exist "%ROOT%\frontend\node_modules" (
    echo   [WARN] Chua co frontend\node_modules. Dang cai dat goi npm...
    pushd "%ROOT%\frontend"
    if exist "package-lock.json" (
        call npm ci --no-audit --no-fund
    ) else (
        call npm install
    )
    if errorlevel 1 (
        popd
        echo   [FAIL] Cai dat thu vien frontend that bai.
        exit /b 1
    )
    popd
    echo   [OK]   Da cai dat xong thu vien frontend.
) else (
    echo   [OK]   Thu vien frontend da day du.
)

if not exist "%ROOT%\.env" (
    echo   [WARN] Chua co file .env o thu muc goc. Copy tu .env.example va dien LLM_API_KEY that.
) else (
    pushd "%ROOT%\backend"
    "!PY_BIN!" -c "from src.config import settings; ok = settings.LLM_API_KEY not in ('', 'sk-...'); print('  [OK]   LLM:', settings.LLM_MODEL, '| Base URL:', settings.LLM_BASE_URL or '(default OpenAI)', '| API key:', 'SET' if ok else 'PLACEHOLDER')" 2>nul
    popd
)
echo.

REM ------------------------------------------------------------
REM 3. KHOI DONG DOCKER - PostgreSQL + Redis - VA MIGRATION
REM ------------------------------------------------------------
echo [3/5] Khoi dong Docker PostgreSQL + Redis va chay Migration...

docker info >nul 2>&1
if errorlevel 1 (
    echo   [FAIL] Docker Desktop chua chay. Hay mo Docker Desktop roi chay lai file nay.
    exit /b 1
)
echo   [OK]   Docker daemon dang hoat dong.

docker compose up -d db redis >nul 2>&1
if errorlevel 1 (
    echo   [FAIL] Khong the khoi dong container db/redis bang docker compose.
    exit /b 1
)
docker compose ps db redis

docker compose exec -T db pg_isready -U ckpa -d ckpa_db >nul 2>&1
if errorlevel 1 (
    echo   [WARN] PostgreSQL dang khoi dong, cho 4 giay...
    timeout /t 4 /nobreak >nul
    docker compose exec -T db pg_isready -U ckpa -d ckpa_db >nul 2>&1
    if errorlevel 1 (
        echo   [FAIL] PostgreSQL chua san sang.
        exit /b 1
    )
)
echo   [OK]   PostgreSQL ckpa_db san sang.

for /f "delims=" %%R in ('docker compose exec -T redis redis-cli ping 2^>nul') do set "REDIS_PONG=%%R"
if /i "!REDIS_PONG!"=="PONG" (
    echo   [OK]   Redis phan hoi PONG.
) else (
    echo   [FAIL] Redis khong phan hoi PONG.
    exit /b 1
)

echo   [*] Chay Alembic migration upgrade head...
pushd "%ROOT%\backend"
"!PY_BIN!" -m alembic upgrade head >nul 2>&1
if errorlevel 1 (
    popd
    echo   [WARN] Alembic upgrade head bao loi - chay thu: cd backend ^&^& "!PY_BIN!" -m alembic upgrade head
) else (
    popd
    echo   [OK]   Database schema da o ban moi nhat.
)
echo.

REM ------------------------------------------------------------
REM 4. MO TERMINAL RIENG CHAY BACKEND :8000 VA FRONTEND :3000
REM ------------------------------------------------------------
echo [4/5] Khoi chay Backend :8000 va Frontend :3000 tren 2 cua so terminal rieng...

set "BE_CODE=000"
for /f "delims=" %%C in ('curl.exe -s -o NUL -w "%%{http_code}" http://localhost:8000/health 2^>nul') do set "BE_CODE=%%C"
if "!BE_CODE!"=="200" (
    echo   [OK]   Backend da chay san tren http://localhost:8000
) else (
    echo   [*] Mo cua so terminal moi cho Backend FastAPI :8000...
    start "CKPA Backend - FastAPI :8000" cmd /k ""chcp 65001 >nul && cd /d "%ROOT%\backend" && echo === CKPA BACKEND FastAPI :8000 === && "%PY_BIN%" -m uvicorn src.main:app --reload --host 0.0.0.0 --port 8000""
)

set "FE_CODE=000"
for /f "delims=" %%C in ('curl.exe -s -o NUL -w "%%{http_code}" http://localhost:3000 2^>nul') do set "FE_CODE=%%C"
if "!FE_CODE!"=="200" (
    echo   [OK]   Frontend da chay san tren http://localhost:3000
) else (
    echo   [*] Mo cua so terminal moi cho Frontend Next.js :3000...
    start "CKPA Frontend - Next.js :3000" cmd /k ""chcp 65001 >nul && cd /d "%ROOT%\frontend" && echo === CKPA FRONTEND Next.js :3000 === && npm run dev""
)
echo.

REM ------------------------------------------------------------
REM 5. CHO VA KIEM TRA THAT CAC API + FRONTEND
REM ------------------------------------------------------------
echo [5/5] Cho Backend va Frontend san sang roi kiem tra API...

set "BE_READY=0"
for /l %%I in (1,1,15) do (
    if "!BE_READY!"=="0" (
        set "BE_CODE=000"
        for /f "delims=" %%C in ('curl.exe -s -o NUL -w "%%{http_code}" http://localhost:8000/health 2^>nul') do set "BE_CODE=%%C"
        if "!BE_CODE!"=="200" (
            set "BE_READY=1"
        ) else (
            timeout /t 1 /nobreak >nul
        )
    )
)

if "!BE_READY!"=="1" (
    echo   [OK]   Backend API san sang: http://localhost:8000/health - HTTP 200
    for /f "delims=" %%B in ('curl.exe -s http://localhost:8000/health 2^>nul') do echo          %%B

    set "DOCS_CODE=000"
    for /f "delims=" %%C in ('curl.exe -s -o NUL -w "%%{http_code}" http://localhost:8000/docs 2^>nul') do set "DOCS_CODE=%%C"
    echo   [OK]   Swagger UI: http://localhost:8000/docs - HTTP !DOCS_CODE!

    pushd "%ROOT%\backend"
    for /f "delims=" %%T in ('"!PY_BIN!" -c "from src.shared.auth import AuthenticatedUser, create_access_token; from src.shared.enums import UserRole; print(create_access_token(AuthenticatedUser(user_id='p4-tra-my', email='tra.my@songnhat.vn', roles=frozenset({UserRole.READER}))))" 2^>nul') do set "SMOKE_TOKEN=%%T"
    popd

    if defined SMOKE_TOKEN (
        set "ME_CODE=000"
        for /f "delims=" %%C in ('curl.exe -s -o NUL -w "%%{http_code}" -H "Authorization: Bearer !SMOKE_TOKEN!" http://localhost:8000/api/v1/identity/me 2^>nul') do set "ME_CODE=%%C"
        if "!ME_CODE!"=="200" (
            echo   [OK]   Auth API /api/v1/identity/me: HTTP 200
        ) else (
            echo   [WARN] Auth API /api/v1/identity/me: HTTP !ME_CODE!
        )
    )
) else (
    echo   [FAIL] Backend chua len sau 15 giay - xem log trong cua so "CKPA Backend - FastAPI :8000".
)

set "FE_READY=0"
for /l %%I in (1,1,20) do (
    if "!FE_READY!"=="0" (
        set "FE_CODE=000"
        for /f "delims=" %%C in ('curl.exe -s -o NUL -w "%%{http_code}" http://localhost:3000/login 2^>nul') do set "FE_CODE=%%C"
        if "!FE_CODE!"=="200" (
            set "FE_READY=1"
        ) else (
            timeout /t 1 /nobreak >nul
        )
    )
)

if "!FE_READY!"=="1" (
    echo   [OK]   Frontend san sang: http://localhost:3000/login - HTTP 200
) else (
    echo   [WARN] Frontend dang compile lan dau hoac chua len sau 20 giay - xem cua so "CKPA Frontend - Next.js :3000".
)

echo.
echo ============================================================
echo   DU AN DA KHOI CHAY
echo   - Login UI : http://localhost:3000/login
echo   - Swagger  : http://localhost:8000/docs
echo   - Health   : http://localhost:8000/health
echo ============================================================
echo   [*] Dang mo ung dung tren trinh duyet: http://localhost:3000/login
start "" "http://localhost:3000/login"
endlocal
exit /b 0
