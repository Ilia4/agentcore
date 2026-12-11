$ErrorActionPreference = 'Stop'
$packageRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$interpreter = $null
foreach ($candidate in (Get-Command python -All -CommandType Application -ErrorAction SilentlyContinue)) {
    if ($candidate.Source -match '\\WindowsApps\\') {
        continue
    }
    & $candidate.Source -c 'import sys; sys.exit(not (3, 12) <= sys.version_info[:2] < (3, 15))'
    if ($LASTEXITCODE -eq 0) {
        $interpreter = $candidate
        break
    }
}
if (!$interpreter) {
    throw 'Python 3.12, 3.13, or 3.14 is required.'
}
Push-Location -LiteralPath $packageRoot
try {
    $action = 'install'
    $rest = $args
    if ($args.Count -gt 0 -and $args[0] -in @('install','enroll','status','diagnose','start','stop','update','uninstall')) {
        $action = $args[0]
        $rest = @($args | Select-Object -Skip 1)
    }
    & $interpreter.Source -m connector.install $action @rest
    $result = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $result
