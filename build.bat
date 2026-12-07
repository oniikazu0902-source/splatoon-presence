@echo off
rem Build dist\splatoon-presence.exe (run setup.bat first to create .venv)
cd /d "%~dp0"
.venv\Scripts\python.exe -m pip install -q --disable-pip-version-check -r requirements.txt pyinstaller
.venv\Scripts\python.exe -c "import tray; tray._icon_image().save('icon.ico', sizes=[(16,16),(32,32),(48,48),(64,64)])"
.venv\Scripts\python.exe -m PyInstaller --noconfirm --onefile --windowed --name splatoon-presence --icon icon.ico --add-data "page.html;." --hidden-import pystray._win32 lpc_main.py
