# Masaustu paketi: backend'i PyInstaller ile tek exe yapar, Tauri ile kurulum dosyasi uretir.
# Kullanim (repo kokunden): powershell -File tools\build_desktop.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$triple = (rustc -vV | Select-String "^host:").Line.Split(" ")[1]
$bin = Join-Path $root "tauri\binaries"
New-Item -ItemType Directory -Force $bin | Out-Null

Write-Host "[1/3] frontend build"
npm run build --prefix frontend
if ($LASTEXITCODE) { throw "frontend build basarisiz" }

Write-Host "[2/3] backend exe (PyInstaller, projeye bagimlilik eklemeden)"
uv run --frozen --with pyinstaller pyinstaller --noconfirm --onefile --name repo-runner-backend `
  --distpath build\desktop --workpath build\pyinstaller --specpath build `
  --collect-submodules uvicorn --add-data "$root\frontend\dist;frontend\dist" backend\desktop.py
if ($LASTEXITCODE) { throw "PyInstaller basarisiz" }
Copy-Item build\desktop\repo-runner-backend.exe (Join-Path $bin "repo-runner-backend-$triple.exe") -Force

Write-Host "[3/3] tauri build"
& frontend\node_modules\.bin\tauri.cmd build
if ($LASTEXITCODE) { throw "tauri build basarisiz" }
Get-ChildItem tauri\target\release\bundle -Recurse -Include *.msi, *.exe | Select-Object FullName, Length
