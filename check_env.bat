@echo off
setlocal enabledelayedexpansion
chcp 65001 >nul

set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
cd /d "%ROOT%"

echo ============================================================
echo   CKPA - KIEM TRA MOI TRUONG, THU VIEN, DOCKER VA API
echo ============================================================
echo.

REM ------------------------------------------------------------
REM 1. KIEM TRA CONG CU NEN
REM ------------------------------------------------------------
echo [1/4] Kiem tra Python, Docker, Curl...

where python >nul 2>&1
if errorlevel 1 (
    echo   [FAIL] Khong tim thay Python trong PATH.
    exit /b 1
)
for /f "delims=" %%V in ('python --version 2^>^&1') do echo   [OK]   %%V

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
REM 2. CHUAN BI THU VIEN BACKEND
REM ------------------------------------------------------------
echo [2/4] Kiem tra va chuan bi thu vien Python (backend)...

python -c "import fastapi, uvicorn, sqlalchemy, asyncpg, alembic, redis, httpx, pytest" >nul 2>&1
if errorlevel 1 (
    echo   [WARN] Thieu thu vien Python. Dang cai dat backend[dev]...
    pushd "%ROOT%\backend"
    python -m pip install -e ".[dev]"
    if errorlevel 1 (
        popd
        echo   [FAIL] Cai dat thu vien that bai.
        exit /b 1
    )
    popd
    echo   [OK]   Da cai dat xong thu vien backend.
) else (
    echo   [OK]   Thu vien backend da day du.
)
echo.

REM ------------------------------------------------------------
REM 3. KIEM THU DOCKER (PostgreSQL + Redis) VA MIGRATION
REM ------------------------------------------------------------
echo [3/4] Kiem tra Docker Desktop, PostgreSQL va Redis...

docker info >nul 2>&1
if errorlevel 1 (
    echo   [FAIL] Docker Desktop chua chay. Hay mo Docker Desktop roi chay lai file nay.
    exit /b 1
)
echo   [OK]   Docker daemon dang hoat dong.

echo   [*] Dam bao container db va redis dang chay...
docker compose up -d db redis >nul 2>&1
if errorlevel 1 (
    echo   [FAIL] Khong the khoi dong container db/redis bang docker compose.
    exit /b 1
)

docker compose ps db redis

docker compose exec -T db pg_isready -U ckpa -d ckpa_db >nul 2>&1
if errorlevel 1 (
    echo   [WARN] PostgreSQL dang khoi dong, cho 3 giay...
    timeout /t 3 /nobreak >nul
    docker compose exec -T db pg_isready -U ckpa -d ckpa_db >nul 2>&1
    if errorlevel 1 (
        echo   [FAIL] PostgreSQL chua san sang.
        exit /b 1
    )
)
echo   [OK]   PostgreSQL (ckpa_db) san sang.

for /f "delims=" %%R in ('docker compose exec -T redis redis-cli ping 2^>nul') do set "REDIS_PONG=%%R"
if /i "!REDIS_PONG!"=="PONG" (
    echo   [OK]   Redis phan hoi PONG.
) else (
    echo   [FAIL] Redis khong phan hoi PONG.
    exit /b 1
)

echo   [*] Chay Alembic migration (upgrade head)...
pushd "%ROOT%\backend"
python -m alembic upgrade head >nul 2>&1
if errorlevel 1 (
    popd
    echo   [WARN] Alembic upgrade head bao loi - chay thu: cd backend ^&^& python -m alembic upgrade head
) else (
    popd
    echo   [OK]   Database schema da o ban moi nhat.
)
echo.

REM ------------------------------------------------------------
REM 4. KIEM TRA CAC API DA CHAY CHUA
REM ------------------------------------------------------------
echo [4/4] Kiem tra trang thai Backend API va Frontend...

set "HEALTH_CODE=000"
for /f "delims=" %%C in ('curl.exe -s -o NUL -w "%%{http_code}" http://localhost:8000/health 2^>nul') do set "HEALTH_CODE=%%C"

if "!HEALTH_CODE!"=="200" (
    echo   [OK]   Backend API dang chay: http://localhost:8000/health - HTTP 200
    for /f "delims=" %%B in ('curl.exe -s http://localhost:8000/health 2^>nul') do echo          %%B

    set "DOCS_CODE=000"
    for /f "delims=" %%C in ('curl.exe -s -o NUL -w "%%{http_code}" http://localhost:8000/docs 2^>nul') do set "DOCS_CODE=%%C"
    echo   [OK]   Swagger UI: http://localhost:8000/docs - HTTP !DOCS_CODE!

    REM Smoke test JWT + /api/v1/identity/me
    pushd "%ROOT%\backend"
    for /f "delims=" %%T in ('python -c "from src.shared.auth import AuthenticatedUser, create_access_token; from src.shared.enums import UserRole; print(create_access_token(AuthenticatedUser(user_id='p4-tra-my', email='tra.my@songnhat.vn', roles=frozenset({UserRole.READER}))))" 2^>nul') do set "SMOKE_TOKEN=%%T"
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
    echo   [WARN] Backend API CHUA chay tren http://localhost:8000 - HTTP !HEALTH_CODE!
    echo          De bat Backend, chay: .\dev.ps1 dev
    echo          Hoac trong CMD:       cd backend ^&^& python -m uvicorn src.main:app --reload --port 8000
)

set "FE_CODE=000"
for /f "delims=" %%C in ('curl.exe -s -o NUL -w "%%{http_code}" http://localhost:3000 2^>nul') do set "FE_CODE=%%C"
if "!FE_CODE!"=="200" (
    echo   [OK]   Frontend dang chay: http://localhost:3000 - HTTP 200
) else (
    echo   [INFO] Frontend chua chay tren http://localhost:3000 - HTTP !FE_CODE! - tuy chon: cd frontend ^&^& npm run dev
)

echo.
echo ============================================================
echo   HOAN TAT KIEM TRA!
echo ============================================================
endlocal
exit /b 0
