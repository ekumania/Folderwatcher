# สร้างไฟล์ dist\FolderWatch.exe
# วิธีใช้: เปิด PowerShell ในโฟลเดอร์นี้แล้วรัน  .\build.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path .venv)) { python -m venv .venv }
.\.venv\Scripts\python.exe -m pip install -q -r requirements.txt pyinstaller

# ไอคอนโปรแกรม
.\.venv\Scripts\python.exe -c "from folderwatch.winsys import make_icon; make_icon(0,256).save('app.ico', sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])"

# ข้อมูลเวอร์ชันใน Properties ของไฟล์ .exe (อ่านจาก folderwatch/__init__.py)
$env:PYTHONIOENCODING = "utf-8"
.\.venv\Scripts\python.exe version_info.py | Out-File -Encoding utf8 version_info.txt

.\.venv\Scripts\pyinstaller.exe --noconfirm --clean --onefile --windowed `
    --name FolderWatch --icon app.ico --version-file version_info.txt `
    --collect-data customtkinter `
    --hidden-import pystray._win32 `
    run.pyw

Write-Host "`nเสร็จแล้ว: $PSScriptRoot\dist\FolderWatch.exe" -ForegroundColor Green
