param(
    [ValidateSet('onefile', 'onedir')]
    [string]$Mode = 'onefile'
)
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $projectPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $projectPython)) {
        throw 'Create .venv and install requirements-build.txt first. See README.md.'
    }
    & $projectPython -m PyInstaller --noconfirm --clean --windowed "--$Mode" `
        --name 'Cigna Claim Checker v1.0.0' `
        --icon 'assets\cigna.ico' --add-data 'assets;assets' `
        --collect-all playwright --collect-submodules kantime_engine `
        launch_cigna.py
    if ($LASTEXITCODE -ne 0) { throw 'Executable build failed.' }
    Write-Host 'Release created in dist. Upload the EXE only after verifying it.'
} finally {
    Pop-Location
}
