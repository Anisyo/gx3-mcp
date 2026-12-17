# gx3-mcp one-step installer (Windows). Run install.cmd, or:
#   powershell -ExecutionPolicy Bypass -File install.ps1 [-AllowPlcWrite] [-NoRegister] [-Uninstall]
# Needs internet the first time. No admin rights, no git, no Python needed beforehand:
# uv (user install) fetches a 64-bit Python 3.12 for the server and a 32-bit one for the GX Works3 COM tools.
param(
    [switch]$AllowPlcWrite,   # register with GX3MCP_ALLOW_PLC_WRITE=1 (online writes + RUN/STOP)
    [switch]$NoRegister,      # build only, do not touch Claude Code's MCP list
    [switch]$Uninstall        # remove the gx3 registration and the two venvs
)
$ErrorActionPreference = 'Stop'
$Repo = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Repo

function Step($t) { Write-Host "`n== $t" -ForegroundColor Cyan }
function Ok($t)   { Write-Host "   OK  $t" -ForegroundColor Green }
function Warn($t) { Write-Host "   !!  $t" -ForegroundColor Yellow }
function Run($exe, [string[]]$a) {
    & $exe @a
    if ($LASTEXITCODE -ne 0) { throw "$exe $($a -join ' ') failed (exit $LASTEXITCODE)" }
}

$claude = Get-Command claude -ErrorAction SilentlyContinue

if ($Uninstall) {
    Step 'Uninstall'
    if ($claude) { & claude mcp remove gx3 -s user 2>$null | Out-Null; Ok 'gx3 removed from Claude Code (user scope)' }
    foreach ($d in '.venv', '.venv32') { if (Test-Path $d) { Remove-Item -Recurse -Force $d; Ok "$d deleted" } }
    Write-Host "`nDone. The repo folder itself was left in place."
    exit 0
}

Step 'Checks'
$gx = 'C:\Program Files (x86)\MELSOFT\GPPW3\GXW3.exe'
if (Test-Path $gx) { Ok "GX Works3 $((Get-Item $gx).VersionInfo.FileVersion)" }
else { Warn 'GX Works3 not found: parameter tools and all GX Works3-driven tools will not work on this PC' }
if ($claude) { Ok "Claude Code: $($claude.Source)" }
elseif (-not $NoRegister) { Warn 'claude not on PATH: the build runs, registration is printed for you to run later' }

Step 'uv'
$uv = Get-Command uv -ErrorAction SilentlyContinue
if (-not $uv) {
    Write-Host '   installing uv (astral.sh, user folder)...'
    Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
    $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
    $uv = Get-Command uv -ErrorAction SilentlyContinue
    if (-not $uv) { throw 'uv install failed. Install it by hand: https://docs.astral.sh/uv/' }
}
$uv = $uv.Source
Ok (& $uv --version)

# Exact interpreter keys, so uv never picks some other Python already on the PC (e.g. a 32-bit 3.13).
$Py64 = 'cpython-3.12-windows-x86_64-none'
$Py32 = 'cpython-3.12-windows-x86-none'

Step 'Python 3.12 64-bit (server) + 32-bit (GX Works3 COM worker)'
Run $uv @('python', 'install', $Py64, $Py32)

Step 'Server venv (.venv)'
# Kept between runs (editable install: an update only needs new repo files + a Claude Code restart),
# so re-running the installer works even while the server is running.
if (-not (Test-Path '.venv\Scripts\python.exe')) { Run $uv @('venv', '.venv', '--python', $Py64) }
$exe = Join-Path $Repo '.venv\Scripts\gx3-mcp.exe'
if (Test-Path $exe) {   # already installed (editable): only sync dependencies, don't rewrite the maybe-running exe
    Run $uv @('pip', 'install', '--python', '.venv\Scripts\python.exe', '-r', 'pyproject.toml')
} else {
    Run $uv @('pip', 'install', '--python', '.venv\Scripts\python.exe', '-e', '.')
}
Run '.venv\Scripts\python.exe' @('-c', 'import gx3mcp.server')
Ok $exe

Step '32-bit worker venv (.venv32, no packages)'
if (-not (Test-Path '.venv32\Scripts\python.exe')) { Run $uv @('venv', '.venv32', '--python', $Py32) }
$bits = & '.venv32\Scripts\python.exe' -c 'import sys; print(64 if sys.maxsize > 2**32 else 32)'
if ($bits -ne '32') { throw ".venv32 is $bits-bit, expected 32" }
Ok '.venv32 is 32-bit (found automatically by the server)'

Step 'Register with Claude Code'
$envArgs = @()
if ($AllowPlcWrite) { $envArgs = @('-e', 'GX3MCP_ALLOW_PLC_WRITE=1') }
$addArgs = @('mcp', 'add', 'gx3', '--scope', 'user') + $envArgs + @('--', $exe)
if ($NoRegister) {
    Warn "skipped (-NoRegister). To register: claude $($addArgs -join ' ')"
} elseif (-not $claude) {
    Warn "claude not found. Run this after installing Claude Code:`n       claude $($addArgs -join ' ')"
} else {
    & claude mcp remove gx3 -s user 2>$null | Out-Null
    Run 'claude' $addArgs
    Ok ('gx3 registered (user scope)' + $(if ($AllowPlcWrite) { ', PLC writes ALLOWED' } else { ', PLC writes off' }))
}

Write-Host "`nDone. Restart Claude Code and type /mcp: gx3 should show as connected." -ForegroundColor Green
Write-Host 'Update later: replace the repo files, run install.cmd again, restart Claude Code.'
