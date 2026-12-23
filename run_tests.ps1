$ErrorActionPreference = 'Stop'
$taskPython = if (Test-Path "$PSScriptRoot\.venv\Scripts\python.exe") {
    "$PSScriptRoot\.venv\Scripts\python.exe"
} else {
    'python'
}
$env:PYTHONIOENCODING = 'utf-8'

Push-Location $PSScriptRoot
try {
    & $taskPython .\tools\run_tests.py @args
    if ($LASTEXITCODE -ne 0) { throw "Project tests failed" }
    & $taskPython .\tools\run_tests.py --root apmap @args
    if ($LASTEXITCODE -ne 0) { throw "Map tests failed" }
} finally {
    Pop-Location
}
