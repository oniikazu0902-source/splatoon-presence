"""Splatoon 3 プレイ状況 (LPC 用・Bot なし)。

- splatoon3.ink からステージ情報を取得して、PC の Discord に Rich Presence を出す
- 家の Wi-Fi / Tailscale 経由の Web ページ (スマホで開く) でモードを切り替える
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path

from aiohttp import web
import pypresence.baseclient as _pypresence_baseclient
from pypresence import AioPresence

try:  # 追加機能 (history.py)。ファイルが無ければ使わない
    import history
except ImportError:
    history = None
from presence import TIMERS, build, recruit_max, title_line
from schedule import MODES, Rotation, Schedules

# exe にしたときは、設定などは exe の隣に置き、page.html は exe の中から読む
FROZEN = getattr(sys, "frozen", False)
ROOT = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
RES = Path(getattr(sys, "_MEIPASS", ROOT))
IDLE_MODES = [k for k in MODES if k != "private"]  # 待機中に表示できるモード
CFG_FILE = ROOT / "config.json"
STATE_FILE = ROOT / "state.json"
URL_FILE = ROOT / "url.txt"

DEFAULT_CFG = {
    "client_id": "1579047162287759474",  # Discord アプリ「Splatoon 3」
    "port": 8765,
    "key": "",  # 空なら初回起動時に自動生成 (URL に含める合言葉)
    "user_agent": "splatoon-presence/1.0 (personal Discord presence)",
    # ステージ2枚の合成画像を返す Cloudflare Worker の URL (cf-worker/)。空なら1枚目だけ
    "image_base": "https://splatoon-presence-img.checkes.workers.dev",
}

_handlers: list[logging.Handler] = [
    RotatingFileHandler(ROOT / "presence.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
]
if sys.stderr:
    _handlers.append(logging.StreamHandler())
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=_handlers)
log = logging.getLogger("splapresence")


def load_cfg() -> dict:
    """設定を読む。初回 (config.json が無い) なら cfg["_first"] = True。"""
    cfg = dict(DEFAULT_CFG)
    first = not CFG_FILE.exists()
    if CFG_FILE.exists():
        cfg |= json.loads(CFG_FILE.read_text(encoding="utf-8"))
    if not cfg.get("key"):
        cfg["key"] = secrets.token_urlsafe(6)
    CFG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    cfg["_first"] = first
    return cfg


def lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # 実際には送信しない
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


PIPE_DIR = "\\\\.\\pipe\\"  # = \\.\pipe\


def pipe_errors() -> dict[str, int]:
    """Discord の IPC パイプごとの、開いたときの Windows のエラー番号 (0 = 開けた)。調査用。"""
    import ctypes
    import os

    k = ctypes.windll.kernel32
    k.CreateFileW.restype = ctypes.c_void_p
    out: dict[str, int] = {}
    try:
        names = [e.name for e in os.scandir(PIPE_DIR) if e.name.startswith("discord-ipc-")]
    except OSError as e:
        return {"scandir": e.winerror or -1}
    for name in names:
        h = k.CreateFileW(PIPE_DIR + name, 0xC0000000, 0, None, 3, 0, None)
        if h not in (None, ctypes.c_void_p(-1).value):
            k.CloseHandle(ctypes.c_void_p(h))
            out[name] = 0
        else:
            out[name] = k.GetLastError()
    return out


def _find_ipc_path(pipe: int | None = None) -> str | None:
    """pypresence の代わりに Discord の IPC パイプを探す。
    pypresence は Python の open() でパイプを試すが、Windows ではそれが失敗して
    「Discord が見つからない」になることがある (2026-12-12 確認)。"""
    if sys.platform != "win32":
        return _orig_get_ipc_path(pipe)
    errs = pipe_errors()
    names = sorted(errs) if pipe is None else [f"discord-ipc-{pipe}"]
    for name in names:
        if errs.get(name) == 0:
            return PIPE_DIR + name
    return None


_orig_get_ipc_path = _pypresence_baseclient.get_ipc_path
_pypresence_baseclient.get_ipc_path = _find_ipc_path


def discord_pipe_denied() -> bool:
    """Discord の IPC パイプはあるのに、アクセスが拒否される (= Discord が管理者で動いている) か。"""
    if sys.platform != "win32":
        return False
    import ctypes
    import os

    k = ctypes.windll.kernel32
    k.CreateFileW.restype = ctypes.c_void_p
    try:
        names = [e.name for e in os.scandir(PIPE_DIR) if e.name.startswith("discord-ipc-")]
    except OSError:
        return False
    denied = False
    for name in names:
        h = k.CreateFileW(PIPE_DIR + name,0xC0000000, 0, None, 3, 0, None)
        if h not in (None, ctypes.c_void_p(-1).value):
            k.CloseHandle(ctypes.c_void_p(h))
            return False  # 開けるパイプがある
        denied = denied or k.GetLastError() == 5  # ERROR_ACCESS_DENIED
    return denied


def _quiet_reset(loop: asyncio.AbstractEventLoop, ctx: dict) -> None:
    """スマホのブラウザが接続を切ったときの ConnectionResetError はログに出さない。"""
    if isinstance(ctx.get("exception"), ConnectionResetError):
        return
    loop.default_exception_handler(ctx)


class Presence:
    def __init__(self, cfg: dict) -> None:
        self.cfg = cfg
        self.sched = Schedules(cfg["user_agent"])
        self.mode: str | None = None
        self.since: int | None = int(time.time())
        self.rpc: AioPresence | None = None
        self.rpc_ok = False
        self.need_admin = False  # Discord が管理者で動いていて接続できない
        self.last_err = ""
        self.last: dict | None = None
        self.next_fetch = 0.0
        self.timer = "auto"
        self.recruit: int | None = None  # 募集中なら今の人数
        self.idle_mode = "salmon"  # 待機中に表示するモード
        self.history = history.History(ROOT, FROZEN) if history else None  # 追加機能
        try:
            s = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if s.get("mode") in MODES:
                self.mode = s["mode"]
            self.since = s.get("since") or int(time.time())  # 待機中も「待機を始めた時刻」を持つ
            if s.get("timer") in TIMERS:
                self.timer = s["timer"]
            if s.get("idle_mode") in IDLE_MODES:
                self.idle_mode = s["idle_mode"]
            if isinstance(s.get("recruit"), int) and s["recruit"] > 0:
                self.recruit = s["recruit"]
        except (FileNotFoundError, ValueError):
            pass

    def save(self) -> None:
        STATE_FILE.write_text(json.dumps({"mode": self.mode, "since": self.since, "timer": self.timer, "recruit": self.recruit,
                                          "idle_mode": self.idle_mode}),
                              encoding="utf-8")

    def set_mode(self, mode: str | None) -> None:
        new = mode if mode in MODES else None
        if new != self.mode:  # 同じモードを押し直しても経過時間はリセットしない (待機中に戻したときも数え直す)
            self.since = int(time.time())
        if new in IDLE_MODES:  # 待機中は直前に遊んでいたモードを出す (プラベはステージが無いので前のまま)
            self.idle_mode = new
        self.mode = new
        self.save()

    def set_timer(self, timer: str) -> None:
        if timer in TIMERS:
            self.timer = timer
            self.save()

    def set_idle_mode(self, mode: str) -> None:
        if mode in IDLE_MODES:
            self.idle_mode = mode
            self.save()

    def set_recruit(self, n: int | None) -> None:
        """募集中にする (n = 今の人数)。0 や None で募集をやめる。"""
        self.recruit = max(1, min(int(n), recruit_max(self.mode))) if n else None
        self.save()

    def set_since(self, minutes_ago: int) -> None:
        """経過時間を「◯分前から遊んでいる」に合わせる (0 でリセット)。"""
        if self.mode:
            self.since = int(time.time()) - max(0, minutes_ago) * 60
            self.save()

    def rotation(self) -> Rotation | None:
        if self.mode:
            return self.sched.rotation(self.mode)
        # 待機中は選んだモードのローテーション (フェス期間外などで無ければサーモンラン)
        return self.sched.rotation(self.idle_mode) or self.sched.salmon()

    async def loop(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:  # noqa: BLE001
                log.exception("更新中にエラー")
            await asyncio.sleep(15)

    async def tick(self) -> None:
        now = time.time()
        if now >= self.next_fetch:
            try:
                await self.sched.fetch()
                nc = self.sched.next_change()
                self.next_fetch = min(nc.timestamp() + 60 if nc else now + 3600, now + 3600)
                log.info("スケジュール取得OK")
            except Exception as e:  # noqa: BLE001
                log.warning("スケジュール取得失敗: %s (5分後に再試行)", e)
                self.next_fetch = now + 300
        await self.push()

    async def push(self) -> None:
        kw, _ = build(self.mode, self.rotation(), self.since, self.timer, self.cfg.get("image_base"),
                      self.recruit, self.idle_mode)
        if not self.rpc_ok:
            try:
                self.rpc = AioPresence(str(self.cfg["client_id"]))
                await asyncio.wait_for(self.rpc.connect(), 10)
                self.rpc_ok, self.last = True, None
                log.info("Discordクライアントに接続しました")
            except PermissionError:
                # Discord が管理者として動いている → こちらも管理者でないと接続できない
                self.need_admin = True
                return
            except Exception as e:  # noqa: BLE001  Discord 未起動
                # pypresence は「管理者の Discord に断られた」も DiscordNotFound にしてしまうので自分で確かめる
                if discord_pipe_denied():
                    self.need_admin = True
                elif repr(e) != self.last_err:  # 同じエラーは1回だけ記録する
                    self.last_err = repr(e)
                    log.warning("Discord に接続できません: %r (パイプ: %s)", e, pipe_errors())
                return
        if kw == self.last:
            return
        try:
            await self.rpc.update(**kw)
            self.last = kw
        except Exception as e:  # noqa: BLE001
            log.warning("Rich Presence 更新失敗: %s", e)
            self.rpc_ok = False


# ---------------- Web ページ ----------------

PAGE_FILE = RES / "page.html"


def tailscale_hosts() -> list[str]:
    """Tailscale の IPv4 と MagicDNS 名 (取れなければ空)。"""
    exe = shutil.which("tailscale") or r"C:\Program Files\Tailscale\tailscale.exe"
    if not Path(exe).exists():
        return []
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    hosts: list[str] = []
    try:
        out = subprocess.run([exe, "status", "--json"], capture_output=True, text=True,
                             encoding="utf-8", timeout=10, creationflags=flags).stdout
        me = json.loads(out).get("Self") or {}
        hosts += [ip for ip in me.get("TailscaleIPs", []) if "." in ip]
        name = (me.get("DNSName") or "").rstrip(".")
        if name:
            hosts.append(name.split(".")[0])  # MagicDNS の短い名前
    except Exception:  # noqa: BLE001
        pass
    return hosts


def state_json(p: Presence) -> dict:
    rot = p.rotation()
    if rot is None:
        title = MODES.get(p.mode, "待機中") if p.mode else "待機中"
        lines, stages, end = ["ステージ情報なし"], [], None
    else:
        title = ("待機中｜" if p.mode is None else "") + title_line(rot)
        lines = []
        if rot.weapons:
            lines.append("ブキ: " + "・".join(rot.weapons))
        if rot.boss:
            lines.append("オカシラ: " + rot.boss)
        stages = [{"name": s.name, "img": s.image} for s in rot.stages]
        end = int(rot.end.timestamp()) if rot.end else None
    return {
        "mode": p.mode,
        "title": title,
        "lines": lines,
        "stages": stages,
        "end": end,
        "since": p.since,
        "timer": p.timer,
        "recruit": p.recruit,
        "recruit_max": recruit_max(p.mode),
        "idle_mode": p.idle_mode,
        "idle_modes": IDLE_MODES,
        "rpc": p.rpc_ok,
        "modes": [{"k": k, "label": v} for k, v in MODES.items()],
        "timers": [{"k": k, "label": v} for k, v in TIMERS.items()],
        "now": int(time.time()),
    }


def qr_page() -> str:
    """url.txt の URL を QR コードにしたページ (スマホのカメラで読む)。"""
    import html

    import qrcode
    import qrcode.image.svg

    parts = []
    lines = URL_FILE.read_text(encoding="utf-8").splitlines() if URL_FILE.exists() else []
    for line in lines:
        label, _, url = line.partition(":")
        url = url.strip()
        if not url:
            continue
        svg = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, box_size=12).to_string(encoding="unicode")
        parts.append(f"<figure>{svg}<figcaption><b>{html.escape(label.strip())}</b><br>"
                     f"<code>{html.escape(url)}</code></figcaption></figure>")
    return ("<!doctype html><meta charset=utf-8><title>スマホ用 QR コード</title>"
            "<style>body{font-family:sans-serif;text-align:center;background:#111;color:#eee}"
            "figure{display:inline-block;margin:16px;padding:16px;background:#fff;color:#111;border-radius:12px}"
            "svg{width:240px;height:240px}code{font-size:12px}</style>"
            "<h2>スマホのカメラで読み取ってください</h2>"
            "<p>家の Wi-Fi は PC と同じ Wi-Fi のとき、Tailscale は外出先からでも使えます</p>" + "".join(parts))


def make_app(p: Presence) -> web.Application:
    key = p.cfg["key"]

    def check(req: web.Request) -> None:
        if req.query.get("k") != key:
            raise web.HTTPForbidden(text="URL が違います (url.txt の URL を開いてください)")

    async def index(req: web.Request) -> web.Response:
        check(req)
        body = PAGE_FILE.read_text(encoding="utf-8")
        if p.history:
            body = body.replace("<!--HISTORY-->", p.history.page_part())
        body = body.replace("__KEY__", json.dumps(key))
        return web.Response(text=body, content_type="text/html", headers={"Cache-Control": "no-store"})

    async def qr(req: web.Request) -> web.Response:
        check(req)
        return web.Response(text=qr_page(), content_type="text/html", headers={"Cache-Control": "no-store"})

    async def api_state(req: web.Request) -> web.Response:
        check(req)
        return web.json_response(state_json(p), headers={"Cache-Control": "no-store"})

    async def api_post(req: web.Request) -> web.Response:
        check(req)
        try:
            data = await req.json()
        except ValueError:
            data = {}
        action = req.match_info["action"]
        if action == "mode":
            p.set_mode(str(data.get("mode") or "") or None)
        elif action == "idle":
            p.set_idle_mode(str(data.get("mode") or ""))
        elif action == "recruit":
            try:
                p.set_recruit(int(data.get("n") or 0))
            except (TypeError, ValueError):
                pass
        elif action == "timer":
            p.set_timer(str(data.get("timer") or ""))
        elif action == "since":
            try:
                if "delta" in data:  # 経過時間を ±分 ずらす
                    cur = (time.time() - p.since) // 60 if p.since else 0
                    p.set_since(int(cur) + int(data["delta"]))
                else:
                    p.set_since(int(data.get("min") or 0))
            except (TypeError, ValueError):
                pass
        else:
            raise web.HTTPNotFound()
        await p.push()
        return web.json_response(state_json(p), headers={"Cache-Control": "no-store"})

    app = web.Application()
    if p.history:
        app.add_routes(p.history.routes(check, open_folder))
    app.add_routes([
        web.get("/", index),
        web.get("/qr", qr),
        web.get("/api/state", api_state),
        web.post("/api/{action}", api_post),
    ])
    return app


def open_folder(path: Path) -> None:
    if sys.platform == "win32":
        subprocess.Popen(["explorer.exe", str(path)])


def panel_url(cfg: dict) -> str:
    return f"http://127.0.0.1:{cfg['port']}/?k={cfg['key']}"


def qr_url(cfg: dict) -> str:
    return f"http://127.0.0.1:{cfg['port']}/qr?k={cfg['key']}"


async def serve(cfg: dict, started: threading.Event, ok: list, wait_port: bool = False) -> None:
    asyncio.get_running_loop().set_exception_handler(_quiet_reset)
    p = Presence(cfg)
    runner = web.AppRunner(make_app(p))
    await runner.setup()
    # 管理者として起動し直したときは、前のプロセスがポートを手放すまで少し待つ
    for i in range(20 if wait_port else 1):
        try:
            await web.TCPSite(runner, "0.0.0.0", int(cfg["port"])).start()
            break
        except OSError:
            if i + 1 < (20 if wait_port else 1):
                await asyncio.sleep(1)
    else:
        log.info("ポート %s が使用中 (すでに起動中?) なので終了します", cfg["port"])
        ok.append(False)
        started.set()
        return
    port, k = cfg["port"], cfg["key"]
    lines = [f"家のWi-Fi:   http://{lan_ip()}:{port}/?k={k}"]
    for h in tailscale_hosts():
        lines.append(f"Tailscale:   http://{h}:{port}/?k={k}")
    URL_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    for line in lines:
        log.info("スマホ用URL %s", line)
    ok.append(p)
    started.set()
    if p.history:
        asyncio.create_task(p.history.loop())
    await p.loop()


def main() -> None:
    if history and history.is_child():  # 追加機能の子プロセス
        history.child_main()
        return

    import tray

    relaunched = "--relaunched" in sys.argv
    cfg = load_cfg()
    started, ok = threading.Event(), []
    threading.Thread(target=lambda: asyncio.run(serve(cfg, started, ok, relaunched)), daemon=True).start()
    started.wait(60)
    if not ok or not ok[0]:
        if not relaunched:
            tray.open_window(panel_url(cfg))  # すでに起動中なら操作画面だけ開く
        return
    p: Presence = ok[0]

    if tray.is_admin():
        log.info("管理者として動いています")
        if tray.autostart_enabled():
            try:
                tray.set_autostart(True)  # 次から確認なしで管理者として自動起動する
            except OSError:
                log.exception("自動起動の登録に失敗")
    else:
        def watch_admin() -> None:
            """Discord が管理者で動いていたら、管理者として起動し直す (UAC の確認が出る)。"""
            while not p.need_admin:
                time.sleep(2)
            log.info("Discord が管理者として動いているので、管理者として起動し直します")
            if tray.relaunch_as_admin():
                os._exit(0)
            log.warning("管理者としての起動が断られました。Discord を普通に起動し直すと接続できます")

        threading.Thread(target=watch_admin, daemon=True).start()

    if cfg["_first"]:  # 初回: 自動起動を ON にして、スマホ用の QR コードを見せる
        try:
            tray.set_autostart(True)
        except OSError:
            log.exception("自動起動の登録に失敗")
        tray.open_url(qr_url(cfg))
    try:
        tray.ensure_shortcut()
    except Exception:  # noqa: BLE001
        log.exception("スタートメニューのショートカットを作れませんでした")

    def quit_app() -> None:
        if p.history and not p.history.before_quit(tray.ask_yes_no):
            return
        os._exit(0)

    tray.run(panel_url(cfg), qr_url(cfg), quit_app)


if __name__ == "__main__":
    main()
