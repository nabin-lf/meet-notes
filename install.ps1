# Sets up Meet Notes on Windows. Finds Python, then install.py does the work.
#   powershell -ExecutionPolicy Bypass -File install.ps1 [--model medium-q5_0] [--no-start]
$ErrorActionPreference = "Stop"
function Find-Python {
    # The py launcher skips the Microsoft Store placeholder that is also called python.exe.
    foreach ($c in @("py", "$env:LOCALAPPDATA\Programs\Python\Launcher\py.exe", "python")) {
        if (Get-Command $c -ErrorAction SilentlyContinue) {
            $exe = & $c -c "import sys; print(sys.executable if sys.version_info >= (3, 9) else '')" 2>$null
            if ($LASTEXITCODE -eq 0 -and $exe) { return $exe }
        }
    }
}
$py = Find-Python
if (-not $py) {
    winget install -e --id Python.Python.3.13 --accept-source-agreements --accept-package-agreements
    $py = Find-Python
}
if (-not $py) { Write-Host "Install Python 3.9 or newer from https://python.org, then run this again."; exit 1 }
& $py -X utf8 "$PSScriptRoot\install.py" @args
exit $LASTEXITCODE
