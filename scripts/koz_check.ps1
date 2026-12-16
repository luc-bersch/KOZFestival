<#
.SYNOPSIS
  De poort vóór elke uitrol van de KOZ Festival-app, voor Windows met Docker Desktop.

.DESCRIPTION
  Draait achter elkaar, en stopt bij de eerste fout:
    1. de tests (standaard de festival-app en de tests van de urenmodule die
       het menu en de toegang raken; met -Volledig de hele suite, ruim 20 minuten);
    2. de controle dat er geen migratie ontbreekt;
    3. de proefuitrol: de productie-image bouwen en starten zoals Railway dat
       doet (DEBUG uit, lege database, eigen sleutels), en daar de rooktest
       scripts/smoke.py tegen draaien, ook ingelogd.

  Na een uitrol:  .\scripts\koz_check.ps1 -Live
  draait alleen de rooktest tegen het echte adres en controleert dat de
  laatste commit er staat.

  Gebruikt de lokale ontwikkeldatabase (compose.dev.yaml) als databaseserver;
  elke stap werkt in een eigen wegwerpdatabase en raakt geen gegevens aan.
#>
param(
    [switch]$Volledig,
    [switch]$Live,
    [string]$Adres = "https://crew.koz-festival.nl"
)
$ErrorActionPreference = "Continue"
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root
$env:PATH = "C:\Program Files\Docker\Docker\resources\bin;C:\Program Files\Git\cmd;" + $env:PATH
$compose = @("compose", "--env-file", ".env.dev", "-f", "compose.dev.yaml")
$failed = $false

function Step([string]$Title) { Write-Host ""; Write-Host "== $Title ==" }
function Fail([string]$Message) { Write-Host "MISLUKT: $Message"; $script:failed = $true }

if ($Live) {
    Step "Rooktest tegen $Adres"
    $commit = (git rev-parse --short=7 HEAD).Trim()
    docker run --rm -v "${root}\scripts:/s:ro" python:3.13-slim python /s/smoke.py $Adres --verwacht $commit
    if ($LASTEXITCODE -ne 0) { Write-Host "MISLUKT: de rooktest op het echte adres faalt."; exit 1 }
    Write-Host "Live in orde."; exit 0
}

$envs = @{}
Get-Content .env.dev | Where-Object { $_ -match '^[A-Z_]+=' } | ForEach-Object { $k, $v = $_ -split '=', 2; $envs[$k] = $v }
$dbUrl = "postgres://feestbouwers:$($envs['POSTGRES_PASSWORD'])@db:5432"

Step "Databaseserver"
docker @compose up -d db | Out-Null
docker @compose exec -T db pg_isready -U feestbouwers -d feestbouwers | Out-Null
if ($LASTEXITCODE -ne 0) { Write-Host "MISLUKT: de database reageert niet. Staat Docker Desktop aan?"; exit 1 }

Step "Tests"
$tests = if ($Volledig) { "festival bezoekers sponsoring uren/tests" } else {
    "festival bezoekers sponsoring uren/tests/test_ui_inventory.py uren/tests/test_account_roles.py uren/tests/test_account_management_edges.py uren/tests/test_role_permissions.py uren/tests/test_passkeys.py uren/tests/test_production_fixes.py uren/tests/test_ui_findings_20261008.py uren/tests/test_worker_operations.py uren/tests/test_endpoint_smoke.py uren/tests/test_request_logging.py uren/tests/test_seizoen_en_uren.py uren/tests/test_audit_findings.py uren/tests/test_credits_engine.py uren/tests/test_credits_payouts.py uren/tests/test_klokknop_uitzonderingen.py uren/tests/test_admin_self_approval.py uren/tests/test_ui_findings_20261009.py uren/tests/test_db_app_role.py"
}
$run = "pip install -q --disable-pip-version-check --root-user-action ignore --cache-dir /tmp/pipcache --require-hashes -r requirements-dev.lock 2>&1 | tail -3; python -m pytest -p no:cacheprovider -q $tests 2>&1 | tail -25; exit `${PIPESTATUS[0]}"
docker run --rm --network kozapp-dev_default -e "DATABASE_URL=$dbUrl/kozcheck" -e "DJANGO_SECRET_KEY=$($envs['DJANGO_SECRET_KEY'])" -e "NFC_MASTER_KEY=$($envs['NFC_MASTER_KEY'])" -e STATIC_ROOT=/tmp/static -e PYTHONDONTWRITEBYTECODE=1 -e HOME=/tmp -v "${root}:/src:ro" -v kozapp-dev_pipcache:/tmp/pipcache -w /src python:3.13-slim bash -c $run
if ($LASTEXITCODE -ne 0) { Fail "er falen tests" }

Step "Migraties"
docker run --rm --network kozapp-dev_default -e "DATABASE_URL=$dbUrl/feestbouwers" -e DJANGO_SECRET_KEY=x -e NFC_MASTER_KEY=$("0" * 64) -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 -v "${root}:/src:ro" -v kozapp-dev_pipcache:/tmp/pipcache -w /src python:3.13-slim bash -c "pip install -q --disable-pip-version-check --root-user-action ignore --cache-dir /tmp/pipcache --require-hashes -r requirements.lock 2>&1 | tail -3; python manage.py makemigrations --check --dry-run"
if ($LASTEXITCODE -ne 0) { Fail "er ontbreekt een migratie" }

Step "Proefuitrol (productie-image, lege database)"
# Een proefcontainer van een afgebroken run houdt de database bezet: eerst weg.
docker rm -f kozproef 2>&1 | Out-Null
docker @compose exec -T db psql -U feestbouwers -d feestbouwers -q -c "DROP DATABASE IF EXISTS kozproef" -c "CREATE DATABASE kozproef" | Out-Null
docker build -q -t kozapp-proef . | Out-Null
if ($LASTEXITCODE -ne 0) { Fail "de image bouwt niet" } else {
    docker rm -f kozproef 2>$null | Out-Null
    $proefWachtwoord = -join ((1..24) | ForEach-Object { '{0:x}' -f (Get-Random -Maximum 16) })
    docker run -d --name kozproef --network kozapp-dev_default -e PORT=3000 -e "DATABASE_URL=$dbUrl/kozproef" -e DEBUG=0 -e ALLOWED_HOSTS=kozproef -e RAILWAY_ENVIRONMENT=proef -e SECURE_COOKIES=0 -e SECURE_SSL_REDIRECT=0 -e INITIAL_ADMIN_USERNAME=beheer -e "INITIAL_ADMIN_FULL_NAME=Proef Beheerder" -e "INITIAL_ADMIN_PASSWORD=$proefWachtwoord" kozapp-proef sh scripts/railway_start.sh | Out-Null
    $up = $false
    foreach ($i in 1..30) {
        Start-Sleep 3
        docker run --rm --network kozapp-dev_default python:3.13-slim python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://kozproef:3000/inloggen/', timeout=5).status == 200 else 1)" 2>&1 | Out-Null
        if ($LASTEXITCODE -eq 0) { $up = $true; break }
    }
    if (-not $up) { Fail "de proefcontainer komt niet op"; docker logs --tail 30 kozproef }
    else {
        docker run --rm --network kozapp-dev_default -e SMOKE_USER=beheer -e "SMOKE_PASSWORD=$proefWachtwoord" -v "${root}\scripts:/s:ro" python:3.13-slim python /s/smoke.py http://kozproef:3000
        if ($LASTEXITCODE -ne 0) { Fail "de rooktest op de proefuitrol faalt" }
        $errors = docker logs kozproef 2>&1 | Select-String -Pattern "Traceback|status=5\d\d"
        if ($errors) { Fail "de proefcontainer logde fouten"; $errors | Select-Object -First 5 | ForEach-Object { Write-Host "  $_" } }
    }
    docker rm -f kozproef 2>$null | Out-Null
}
docker @compose exec -T db psql -U feestbouwers -d feestbouwers -q -c "DROP DATABASE IF EXISTS kozproef" | Out-Null

Write-Host ""
if ($failed) { Write-Host "NIET uitrollen: de controle is mislukt."; exit 1 }
Write-Host "Alles in orde. Uitrollen kan: git push github koz:main, daarna .\scripts\koz_check.ps1 -Live"
