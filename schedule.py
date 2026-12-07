"""splatoon3.ink からスケジュールを取得して、今のステージ情報を返す。"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

import aiohttp

BASE = "https://splatoon3.ink/data"

# スラッシュコマンドで選べるモード (key -> 表示名)
MODES: dict[str, str] = {
    "regular": "ナワバリバトル",
    "challenge": "バンカラマッチ (チャレンジ)",
    "open": "バンカラマッチ (オープン)",
    "x": "Xマッチ",
    "event": "イベントマッチ",
    "fest_open": "フェスマッチ (オープン)",
    "fest_challenge": "フェスマッチ (チャレンジ)",
    "salmon": "サーモンラン",
    "private": "プライベートマッチ",
}


@dataclass
class Stage:
    name: str
    image: str | None


@dataclass
class Rotation:
    title: str
    rule: str | None = None
    rule_id: str | None = None  # AREA / LOFT / GOAL / CLAM / TURF_WAR など
    stages: list[Stage] = field(default_factory=list)
    start: datetime | None = None
    end: datetime | None = None
    weapons: list[str] = field(default_factory=list)
    boss: str | None = None
    boss_id: str | None = None  # 英語名 (Cohozuna など)。アイコンの選択に使う


def _t(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _find(nodes, now):
    for n in nodes or []:
        if _t(n["startTime"]) <= now < _t(n["endTime"]):
            return n
    return None


class Schedules:
    def __init__(self, user_agent: str):
        self.user_agent = user_agent
        self.data: dict | None = None
        self.ja: dict = {}

    async def fetch(self) -> None:
        headers = {"User-Agent": self.user_agent}
        timeout = aiohttp.ClientTimeout(total=20)
        async with aiohttp.ClientSession(headers=headers, timeout=timeout) as s:
            async with s.get(f"{BASE}/schedules.json") as r:
                r.raise_for_status()
                data = (await r.json(content_type=None))["data"]
            async with s.get(f"{BASE}/locale/ja-JP.json") as r:
                r.raise_for_status()
                ja = await r.json(content_type=None)
        self.load(data, ja)

    def load(self, data: dict, ja: dict) -> None:
        self.data, self.ja = data, ja

    # ---- 翻訳 ----
    def _name(self, cat: str, obj: dict, key: str = "id") -> str:
        return self.ja.get(cat, {}).get(obj.get(key), {}).get("name") or obj.get("name") or "?"

    def _weapon(self, w: dict) -> str:
        name = self.ja.get("weapons", {}).get(w.get("__splatoon3ink_id"), {}).get("name")
        if name:
            return name
        return {"Random": "ランダム"}.get(w.get("name"), w.get("name") or "?")

    def _vs(self, title: str, setting: dict, period: dict) -> Rotation:
        stages = [
            Stage(self._name("stages", st), (st.get("image") or {}).get("url"))
            for st in setting.get("vsStages", [])
        ]
        return Rotation(
            title=title,
            rule=self._name("rules", setting["vsRule"]),
            rule_id=setting["vsRule"].get("rule"),
            stages=stages,
            start=_t(period["startTime"]),
            end=_t(period["endTime"]),
        )

    # ---- 取得 ----
    def rotation(self, mode: str, now: datetime | None = None) -> Rotation | None:
        """mode の今のローテーション。該当なし(フェス期間外など)は None。"""
        if not self.data:
            return None
        now = now or datetime.now(timezone.utc)
        d = self.data
        title = MODES.get(mode, mode)

        if mode == "regular":
            n = _find(d["regularSchedules"]["nodes"], now)
            if n and n.get("regularMatchSetting"):
                return self._vs(title, n["regularMatchSetting"], n)
        elif mode in ("challenge", "open"):
            n = _find(d["bankaraSchedules"]["nodes"], now)
            for s in (n or {}).get("bankaraMatchSettings") or []:
                if s.get("bankaraMode") == mode.upper():
                    return self._vs(title, s, n)
        elif mode == "x":
            n = _find(d["xSchedules"]["nodes"], now)
            if n and n.get("xMatchSetting"):
                return self._vs(title, n["xMatchSetting"], n)
        elif mode.startswith("fest_"):
            want = {"fest_open": ("REGULAR", "OPEN"), "fest_challenge": ("CHALLENGE",)}[mode]
            n = _find(d["festSchedules"]["nodes"], now)
            for s in (n or {}).get("festMatchSettings") or []:
                if s.get("festMode") in want:
                    return self._vs(title, s, n)
        elif mode == "event":
            for n in d["eventSchedules"]["nodes"]:
                p = _find(n.get("timePeriods"), now)
                if p:
                    s = n["leagueMatchSetting"]
                    ev = self._name("events", s["leagueMatchEvent"])
                    return self._vs(f"イベント: {ev}", s, p)
        elif mode == "salmon":
            return self.salmon(now)
        elif mode == "private":
            return Rotation(title)
        return None

    def salmon(self, now: datetime | None = None) -> Rotation | None:
        if not self.data:
            return None
        now = now or datetime.now(timezone.utc)
        c = self.data["coopGroupingSchedule"]
        for key, label in (
            ("teamContestSchedules", "バイトチームコンテスト"),
            ("bigRunSchedules", "ビッグラン"),
            ("regularSchedules", "サーモンラン"),
        ):
            n = _find((c.get(key) or {}).get("nodes"), now)
            if not n:
                continue
            st = n["setting"]
            cs = st["coopStage"]
            img = (cs.get("image") or cs.get("thumbnailImage") or {}).get("url")
            return Rotation(
                title=label,
                stages=[Stage(self._name("stages", cs), img)],
                start=_t(n["startTime"]),
                end=_t(n["endTime"]),
                weapons=[self._weapon(w) for w in st.get("weapons", [])],
                boss=self._name("bosses", st["boss"]) if st.get("boss") else None,
                boss_id=(st.get("boss") or {}).get("name"),
            )
        return None

    def next_change(self, now: datetime | None = None) -> datetime | None:
        """次にどれかのローテーションが切り替わる時刻。"""
        if not self.data:
            return None
        now = now or datetime.now(timezone.utc)
        times: list[datetime] = []

        def collect(nodes):
            for n in nodes or []:
                for p in [n, *(n.get("timePeriods") or [])]:
                    for k in ("startTime", "endTime"):
                        if p.get(k):
                            times.append(_t(p[k]))

        d = self.data
        for k in ("regularSchedules", "bankaraSchedules", "xSchedules", "eventSchedules", "festSchedules"):
            collect((d.get(k) or {}).get("nodes"))
        for v in d["coopGroupingSchedule"].values():
            if isinstance(v, dict):
                collect(v.get("nodes"))
        future = [t for t in times if t > now]
        return min(future) if future else None
