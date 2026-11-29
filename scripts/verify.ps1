param([switch]$WithE2E)

$ErrorActionPreference = 'Stop'
# Handle native failures explicitly in Windows PowerShell and PowerShell 7.
$PSNativeCommandUseErrorActionPreference = $false

function Invoke-Check {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
}

$repo = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $repo
try {
    Write-Host '== Repository hygiene =='
    Invoke-Check python @('scripts/check_repo_hygiene.py')

    Write-Host '== Ruff lint and format =='
    $ruffArgs = @('check', '--isolated', '--select', 'E4,E7,E9,F', 'backend/', 'scripts/', 'e2e/')
    $formatArgs = @('format', '--isolated', '--check', 'backend/', 'scripts/', 'e2e/')
    if (Get-Command ruff -CommandType Application -ErrorAction SilentlyContinue) {
        Invoke-Check ruff $ruffArgs
        Invoke-Check ruff $formatArgs
    } else {
        $ruffTool = @('tool', 'run', '--from', 'ruff==0.14.10', 'ruff')
        Invoke-Check uv ($ruffTool + $ruffArgs)
        Invoke-Check uv ($ruffTool + $formatArgs)
    }

    Push-Location -LiteralPath (Join-Path $repo 'backend')
    try {
        Write-Host '== Backend pytest =='
        Invoke-Check uv @('run', '--extra', 'test', 'python', '-m', 'pytest', 'tests')
    } finally {
        Pop-Location
    }

    $npm = if ($env:OS -eq 'Windows_NT') { 'npm.cmd' } else { 'npm' }
    Push-Location -LiteralPath (Join-Path $repo 'frontend')
    try {
        Write-Host '== Frontend Jest =='
        $previousCI = $env:CI
        try {
            $env:CI = 'true'
            # CRA's absolute test globs can miss tests below dotted Windows directories.
            Invoke-Check $npm @('test', '--', '--watchAll=false', '--testMatch', '**/src/**/__tests__/**/*.{js,jsx,ts,tsx}', '**/src/**/*.{spec,test}.{js,jsx,ts,tsx}')
        } finally {
            $env:CI = $previousCI
        }

        Write-Host '== Frontend production build =='
        Invoke-Check $npm @('run', 'build')
    } finally {
        Pop-Location
    }

    if ($WithE2E) {
        Write-Host '== Chromium E2E =='
        Invoke-Check uv @('run', '--project', 'backend', '--locked', '--extra', 'test', '--extra', 'e2e', 'python', '-m', 'pytest', 'e2e/test_golden_journeys.py')
    }
} finally {
    Pop-Location
}
