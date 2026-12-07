"""タスクトレイのアイコン (QR コード表示 / 自動起動の ON・OFF / 終了)。"""
from __future__ import annotations

import os
import sys
import webbrowser
import winreg
from pathlib import Path
from typing import Callable

import pystray
from PIL import Image, ImageDraw

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "SplatoonPresence"
# 旧 setup.bat が作るスタートアップのショートカット
STARTUP_LNK = Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs\Startup\splatoon-presence.lnk"


def _command() -> str:
    """自動起動で実行するコマンド。"""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    return f'"{pyw if pyw.exists() else exe}" "{Path(__file__).resolve().parent / "lpc_main.py"}"'


def autostart_enabled() -> bool:
    if STARTUP_LNK.exists():
        return True
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, RUN_NAME)
        return True
    except OSError:
        return False


def set_autostart(on: bool) -> None:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, _command())
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except OSError:
                pass
    if not on and STARTUP_LNK.exists():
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
