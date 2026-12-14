"""タスクトレイのアイコン (操作画面 / QR コード表示 / 自動起動の ON・OFF / 終了)。"""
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
    if r.returncode != 0 and args[0] != "/Query":
        import logging

        logging.getLogger("splapresence").warning("schtasks %s に失敗: %s", args[0],
                                              (r.stderr or r.stdout).decode("cp932", "ignore").strip())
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


def _task_enabled() -> bool:
    r = subprocess.run(["schtasks", "/Query", "/TN", TASK_NAME, "/XML"], capture_output=True, creationflags=_NO_WINDOW)
    if r.returncode != 0:
        return False
    xml = r.stdout.decode("utf-16", "ignore") if r.stdout[:2] in (b"\xff\xfe", b"\xfe\xff") else r.stdout.decode("utf-8", "ignore")
    return "<Enabled>false</Enabled>" not in xml.split("<Triggers>")[0] + xml.split("</Triggers>")[-1].split("<Actions")[0]


def _create_task() -> None:
    """ログオンしたら管理者として起動するタスク。電源につながっていなくても動かし、時間で止めない。"""
    import tempfile
    from xml.sax.saxutils import escape

    exe, args = _program()
    user = escape(f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}")
    xml = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers><LogonTrigger><Enabled>true</Enabled><UserId>{user}</UserId><Delay>PT15S</Delay></LogonTrigger></Triggers>
  <Principals><Principal id="Author"><UserId>{user}</UserId><LogonType>InteractiveToken</LogonType>
    <RunLevel>HighestAvailable</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author"><Exec><Command>{escape(exe)}</Command>{f"<Arguments>{escape(args)}</Arguments>" if args else ""}</Exec></Actions>
</Task>
"""
    fd, path = tempfile.mkstemp(suffix=".xml")
    os.close(fd)
    try:
        Path(path).write_text(xml, encoding="utf-16")
        _schtasks("/Create", "/F", "/TN", TASK_NAME, "/XML", path)
    finally:
        Path(path).unlink(missing_ok=True)


def autostart_enabled() -> bool:
    return STARTUP_LNK.exists() or _run_key_exists() or (_task_exists() and _task_enabled())


def ensure_shortcut() -> None:
    """スタートメニューにショートカットを置く (exe は見つけにくい場所にあるので)。"""
    if not getattr(sys, "frozen", False):
        return
    lnk = Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs/Splatoon プレイ状況.lnk"
    if lnk.exists():
        return
    exe = sys.executable
    ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK);$s.TargetPath=$env:EXE;"
          "$s.WorkingDirectory=Split-Path $env:EXE;$s.IconLocation=$env:EXE+',0';$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], env={**os.environ, "LNK": str(lnk), "EXE": exe},
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=30)


def set_autostart(on: bool) -> None:
    """自動起動の ON/OFF。管理者で動いているときは、管理者として起動するタスクを登録する
    (Discord が管理者で動いていると、管理者のアプリからしか接続できないため)。"""
    admin = is_admin()
    use_task = on and admin
    if use_task:
        # ログオン時に、確認なしで管理者として起動する
        _create_task()
    elif _task_exists():
        if not _schtasks("/Delete", "/F", "/TN", TASK_NAME):
            _schtasks("/Change", "/TN", TASK_NAME, "/DISABLE")  # 消せなければ止めておく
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


TITLE = "Splatoon 3 Discord プレイ状況"


def ask_yes_no(text: str) -> bool:
    """はい/いいえ の確認ダイアログ。"""
    # YESNO | 警告 | 前面に出して操作できるようにする | 最前面
    r = ctypes.windll.user32.MessageBoxW(None, text, TITLE, 0x04 | 0x30 | 0x10000 | 0x40000)
    return r == 6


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


# アドレスバーの無いウィンドウ (--app) で開ける、Chromium 系のブラウザ
_APP_BROWSERS = ("vivaldi.exe", "brave.exe", "chrome.exe", "msedge.exe", "opera.exe", "chromium.exe")


def _default_browser() -> str | None:
    """Windows の「既定のブラウザ」の exe。"""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\Shell\Associations"
                            r"\UrlAssociations\https\UserChoice") as k:
            prog = winreg.QueryValueEx(k, "ProgId")[0]
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, prog + r"\shell\open\command") as k:
            cmd = winreg.QueryValueEx(k, "")[0]
    except OSError:
        return None
    exe = cmd.split('"')[1] if cmd.startswith('"') else cmd.split(" ")[0]
    return exe if Path(exe).exists() else None


def _run_unelevated(exe: str, args: str) -> bool:
    """管理者で動いていても、普通の権限で起動する (ブラウザを管理者で開かないように)。
    管理者のときはショートカットを作って explorer に開かせる (explorer は普通の権限で動いているため)。"""
    try:
        if not is_admin():
            subprocess.Popen(f'"{exe}" {args}', creationflags=_NO_WINDOW)
            return True
        lnk = Path(os.environ.get("TEMP", ".")) / "splatoon-presence-panel.lnk"
        ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK);"
              "$s.TargetPath=$env:EXE;$s.Arguments=$env:ARGS;$s.Save()")
        env = dict(os.environ, LNK=str(lnk), EXE=exe, ARGS=args)
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], env=env, capture_output=True,
                           creationflags=_NO_WINDOW)
        if r.returncode != 0 or not lnk.exists():
            return False
        subprocess.Popen(["explorer.exe", str(lnk)])
        return True
    except OSError:
        return False


def open_url(url: str) -> None:
    """いつものブラウザで開く。"""
    if is_admin():
        subprocess.Popen(["explorer.exe", url])  # explorer 経由だと普通の権限で開く
    else:
        webbrowser.open(url)


def open_window(url: str) -> None:
    """操作画面を、既定のブラウザのアドレスバーの無い小さいウィンドウで開く。
    (Chromium 系でなければ普通にタブで開く)"""
    exe = _default_browser()
    if exe and Path(exe).name.lower() in _APP_BROWSERS and _run_unelevated(exe, f"--app={url} --window-size=1100,980"):
        return
    open_url(url)


def run(panel_url: str, qr_url: str, on_quit: Callable[[], None]) -> None:
    """トレイアイコンを出して、終了が選ばれるまで待つ (メインスレッドで呼ぶ)。"""

    last = [0.0]

    def toggle(icon: pystray.Icon, item: pystray.MenuItem) -> None:
        import logging
        import time

        if time.monotonic() - last[0] < 1.5:  # 2回続けて押されたときは1回とみなす
            return
        last[0] = time.monotonic()
        want = not autostart_enabled()
        set_autostart(want)
        now = autostart_enabled()
        logging.getLogger("splapresence").info("Windows の起動時に起動: %s → %s", "ON" if want else "OFF",
                                                "ON" if now else "OFF")
        icon.update_menu()

    def quit_(icon: pystray.Icon, item: pystray.MenuItem) -> None:
        icon.title = "終了しています…"
        on_quit()  # 取り込みを確かめてから終了する (やめたときは戻ってくる)
        icon.title = TITLE

    menu = pystray.Menu(
        pystray.MenuItem("操作画面を開く", lambda: open_window(panel_url), default=True),
        pystray.MenuItem("スマホ用の QR コードを表示", lambda: open_url(qr_url)),
        pystray.MenuItem("Windows の起動時に起動", toggle, checked=lambda item: autostart_enabled()),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("終了", quit_),
    )
    pystray.Icon("splatoon-presence", _icon_image(), TITLE, menu).run()
