"""タスクトレイのアイコン (QR コード表示 / 自動起動の ON・OFF / 終了)。"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import webbrowser
import winreg
from pathlib import Path
from typing import Callable

import pystray
from PIL import Image, ImageDraw

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "SplatoonPresence"
TASK_NAME = "SplatoonPresence"  # 管理者として自動起動するときのタスクスケジューラのタスク
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# 旧 setup.bat が作るスタートアップのショートカット
STARTUP_LNK = Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs\Startup\splatoon-presence.lnk"


def _program() -> tuple[str, str]:
    """(実行ファイル, 引数)。exe ならそれ自身、Python なら pythonw.exe lpc_main.py。"""
    if getattr(sys, "frozen", False):
        return sys.executable, ""
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    return str(pyw if pyw.exists() else exe), f'"{Path(__file__).resolve().parent / "lpc_main.py"}"'


def _command() -> str:
    exe, args = _program()
    return f'"{exe}" {args}'.strip()


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except OSError:
        return False


def relaunch_as_admin() -> bool:
    """管理者として起動し直す (UAC の確認が出る)。断られたら False。"""
    exe, args = _program()
    args = (args + " --relaunched").strip()
    r = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, args, str(Path(exe).parent), 1)
    return r > 32


def _schtasks(*args: str) -> bool:
    r = subprocess.run(["schtasks", *args], capture_output=True, creationflags=_NO_WINDOW)
    return r.returncode == 0


def _task_exists() -> bool:
    return _schtasks("/Query", "/TN", TASK_NAME)


def _run_key_exists() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, RUN_NAME)
        return True
    except OSError:
        return False


def autostart_enabled() -> bool:
    return STARTUP_LNK.exists() or _run_key_exists() or _task_exists()


def set_autostart(on: bool) -> None:
    """自動起動の ON/OFF。管理者で動いているときは、管理者として起動するタスクを登録する
    (Discord が管理者で動いていると、管理者のアプリからしか接続できないため)。"""
    admin = is_admin()
    use_task = on and admin
    if use_task:
        # ログオン時に、確認なしで管理者として起動する
        _schtasks("/Create", "/F", "/TN", TASK_NAME, "/SC", "ONLOGON", "/RL", "HIGHEST",
                  "/DELAY", "0000:15", "/TR", _command())
    elif _task_exists():
        _schtasks("/Delete", "/F", "/TN", TASK_NAME)
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on and not use_task:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, _command())
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except OSError:
                pass
    if (use_task or not on) and STARTUP_LNK.exists():
        STARTUP_LNK.unlink()


def _icon_image() -> Image.Image:
    """イカっぽいオレンジの丸 (アイコン画像ファイルを持たずに描く)。"""
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((4, 4, 60, 60), fill=(250, 110, 20, 255))
    d.ellipse((17, 22, 29, 38), fill=(255, 255, 255, 255))
    d.ellipse((35, 22, 47, 38), fill=(255, 255, 255, 255))
    d.ellipse((21, 27, 27, 35), fill=(20, 20, 20, 255))
    d.ellipse((39, 27, 45, 35), fill=(20, 20, 20, 255))
    return img


def run(qr_url: str, on_quit: Callable[[], None]) -> None:
    """トレイアイコンを出して、終了が選ばれるまで待つ (メインスレッドで呼ぶ)。"""

    def toggle(icon: pystray.Icon, item: pystray.MenuItem) -> None:
        set_autostart(not autostart_enabled())

    def quit_(icon: pystray.Icon, item: pystray.MenuItem) -> None:
        icon.stop()
        on_quit()

    menu = pystray.Menu(
        pystray.MenuItem("スマホ用の QR コードを表示", lambda: webbrowser.open(qr_url), default=True),
        pystray.MenuItem("Windows の起動時に起動", toggle, checked=lambda item: autostart_enabled()),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("終了", quit_),
    )
    pystray.Icon("splatoon-presence", _icon_image(), "Splatoon 3 Discord プレイ状況", menu).run()
