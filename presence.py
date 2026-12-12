"""Rotation から Rich Presence と Bot ステータスの中身を組み立てる。"""
from __future__ import annotations

import re

from pypresence.types import StatusDisplayType

from schedule import MODES, Rotation

# ルールのアイコン (Inkipedia の公開画像。Discord は公開 URL の画像を直接表示できる)
_WIKI = "https://cdn.wikimg.net/en/splatoonwiki/images/"
RULE_ICONS = {
    "TURF_WAR": _WIKI + "2/20/Mode_Icon_Regular_Battle_S2_2.png",
    "AREA": _WIKI + "3/38/S3_icon_Splat_Zones.png",
    "LOFT": _WIKI + "b/bc/S3_icon_Tower_Control.png",
    "GOAL": _WIKI + "1/12/S3_icon_Rainmaker.png",
    "CLAM": _WIKI + "e/e3/S3_icon_Clam_Blitz.png",
    "TRI_COLOR": _WIKI + "7/7c/S3_icon_Tricolor_Turf_War.png",
}

# プライベートマッチのマーク (ステージ情報が無いので大きい画像に使う)
PRIVATE_ICON = _WIKI + "thumb/5/5b/S2_Icon_Private_Battle.svg/512px-S2_Icon_Private_Battle.svg.png"

# オカシラのアイコン (英語名 -> URL)
BOSS_ICONS = {
    "Cohozuna": _WIKI + "8/8b/S3_Icon_Cohozuna.png",
    "Horrorboros": _WIKI + "4/4d/S3_Icon_Horrorboros.png",
    "Megalodontia": _WIKI + "4/40/S3_Icon_Megalodontia.png",
    "Triumvirate": _WIKI + "0/0c/S3_Icon_Triumvirate.png",
}

BUTTONS = [{"label": "スケジュール (splatoon3.ink)", "url": "https://splatoon3.ink/"}]


def _clip(s: str | None, n: int = 128) -> str | None:
    if s is None:
        return None
    s = s if len(s) >= 2 else s + " "  # Discord は2文字以上必須
    return s if len(s) <= n else s[: n - 1] + "…"


def _salmon_lines(rot: Rotation) -> tuple[str, str]:
    """ブキ4つを2行に分ける (1行に並べると見切れる)。"""
    w = rot.weapons or ["?"]
    half = (len(w) + 1) // 2
    return "・".join(w[:half]), "・".join(w[half:]) or "　"


# プレイ時間の表示方法 (key -> 表示名)
TIMERS: dict[str, str] = {
    "auto": "自動（遊んでいる間は経過時間、待機中は待機してからの時間）",
    "elapsed": "経過時間",
    "remaining": "ステージ切り替えまでの残り時間",
    # 「表示しない」は Discord が勝手に経過時間を出すので無理 → 代わりに待機中だけ残り時間にする自動
    "auto_remaining": "自動(残り)（遊んでいる間は経過時間、待機中はステージ切り替えまでの残り時間）",
}


def _apply_timer(kw: dict, timer: str, playing: bool, since: int | None, rot: Rotation | None) -> None:
    kw.pop("start", None)
    kw.pop("end", None)
    t = timer if timer in TIMERS else "auto"
    if t == "auto":
        # 待機中は「待機を始めてからの時間」。サーモンランの残り時間は40時間ほどあって大きな数字になり変
        # (時間を渡さなくても Discord が勝手に接続からの経過時間を出すので、意味のある時刻を渡す)
        t = "elapsed"
    elif t == "auto_remaining":
        t = "elapsed" if playing else "remaining"
    if t == "elapsed" and since:
        kw["start"] = since
    elif t == "remaining" and rot and rot.end:
        kw["end"] = int(rot.end.timestamp())


def recruit_max(mode: str | None) -> int:
    """募集の最大人数 (プラベは10人、それ以外は4人)。"""
    return 10 if mode == "private" else 4


def build(mode: str | None, rot: Rotation | None, since: int | None, timer: str = "auto",
          combo_base: str | None = None, recruit: int | None = None,
          idle_mode: str = "salmon") -> tuple[dict, str]:
    """(pypresence.update に渡す引数, Bot のカスタムステータス文) を返す。

    mode が None = 遊んでいない → サーモンラン情報を表示する。
    timer = プレイ時間の表示方法 (TIMERS のキー)。
    combo_base = ステージ2枚を合成する Worker の URL (空なら1枚目だけ)。
    recruit = 募集中なら今の人数 (None なら募集していない)。
    idle_mode = 待機中に表示するモード (rot はそのモードのローテーション)。
    """
    kind = mode or idle_mode  # 見た目を決めるモード (待機中は idle_mode)
    if mode is None and rot is not None and not rot.rule_id and kind != "salmon":
        kind = "salmon"  # 待機中に選んだモードがフェス期間外などで取れず、サーモンランで代用したとき
    kw, bot = _build(mode, rot, since, kind)
    _apply_timer(kw, timer, mode is not None, since, rot)
    combo = _combo_image(combo_base, rot) if kind != "salmon" else _square_image(combo_base, rot)
    if combo:
        kw["large_image"] = combo
    if recruit:
        mx = recruit_max(mode)
        n = max(1, min(recruit, mx))
        full = n >= mx  # 満員になったら「募集中」の文字だけ消す (人数は残す)
        if mode == "private":
            # プラベ: 太字の行 =「募集中｜プライベートマッチ」、2行目 = プライベートマッチ (3/10)
            if not full:
                kw["name"] = "募集中｜プライベートマッチ"
            kw["state"] = "プライベートマッチ"
            kw["party_size"] = [n, mx]
            kw["party_id"] = "splapresence-recruit"
        elif rot and kind != "salmon":
            # 対戦: 太字の行 =「募集中｜ガチエリア」、2行目 = ステージ、3行目 = モード (2/4)
            # (人数は Discord が3行目の後ろに付けるので、短いモード名を3行目にして見切れないようにする)
            if not full:
                kw["name"] = f"募集中｜{rot.rule or rot.title}"
            kw["party_size"] = [n, mx]
            kw["party_id"] = "splapresence-recruit"
            d, st = kw.get("details"), kw.get("state")
            if d and st:
                kw["details"], kw["state"] = st, d
        else:
            # サーモンラン/待機中: 2・3行目はブキなので入れ替えず、人数は太字の行に入れる
            what = rot.title if rot else ""
            head = f"{n}/{mx}" if full else f"募集中 {n}/{mx}"
            kw["name"] = f"{head}｜{what}" if what else head
    # 太字の行 (name) を「Splatoon 3 ガチヤグラ」にしているので、フレンド一覧/DM一覧もそれを出す
    kw["status_display_type"] = StatusDisplayType.NAME
    return kw, bot


_STAGE_ID = re.compile(r"/([0-9a-f]{64}_\d+)\.png$")


def _combo_image(base: str | None, rot: Rotation | None) -> str | None:
    """ステージ2枚を上下に並べた画像の URL (cf-worker/ の Cloudflare Worker が作る)。"""
    if not base or not rot or len(rot.stages) < 2:
        return None
    ids = [_STAGE_ID.search(s.image or "") for s in rot.stages[:2]]
    if not all(ids):
        return None
    return f"{base.rstrip('/')}/v/{ids[0].group(1)}/{ids[1].group(1)}.jpg"


def _square_image(base: str | None, rot: Rotation | None) -> str | None:
    """ステージ1枚を正方形に切り抜いた画像の URL (サーモンラン用)。
    横長の画像をそのまま渡すと、Discord が小さく縮めてから正方形に切り抜くのでボケる。"""
    if not base or not rot or not rot.stages:
        return None
    m = _STAGE_ID.search(rot.stages[0].image or "")
    return f"{base.rstrip('/')}/s/{m.group(1)}.jpg" if m else None


def _build(mode: str | None, rot: Rotation | None, since: int | None, kind: str | None = None) -> tuple[dict, str]:
    kind = kind or mode or "salmon"
    # ボタンを付けると、Discord側でアクティビティごと他の人に表示されなくなるため付けない (2026-12-07 確認)
    kw: dict = {}

    if rot is None:
        label = MODES.get(mode, "待機中") if mode else "待機中"
        kw |= {"details": label, "state": "ステージ情報なし"}
        if mode:
            kw["start"] = since
        return _finish(kw), label

    if kind == "salmon":
        # 太字の行 = 「Splatoon 3 サーモンラン」、2行目と3行目 = ブキ (ステージ名は画像にマウスを乗せると出る)
        details, state = _salmon_lines(rot)
        st = rot.stages[0] if rot.stages else None
        large_text = st.name if st else None
        if rot.boss:
            large_text = f"{large_text}（オカシラ: {rot.boss}）"
        # 待機中は「待機中｜サーモンラン」(「Splatoon 3 サーモンラン（待機中）」だと PC 表示で見切れる)
        name = f"待機中｜{rot.title}" if mode is None else f"Splatoon 3 {rot.title}"
        kw |= {"name": name, "details": details, "state": state, "large_image": st and st.image,
               "large_text": large_text}
        icon = BOSS_ICONS.get(rot.boss_id or "")
        if icon:  # 右下の小さい丸 = オカシラ
            kw |= {"small_image": icon, "small_text": f"オカシラ: {rot.boss}"}
        if mode is None:
            if rot.end:
                kw["end"] = int(rot.end.timestamp())  # ローテ終了までの残り時間
            bot = f"🐟 {details}｜{state}"
        else:
            kw["start"] = since
            bot = f"🎮 {details}｜{state}"
        return _finish(kw), bot

    if mode == "private":
        # プラベ: ステージ情報が無いので、プラベのマークを大きく出して2・3行目は空ける
        kw |= {"name": "Splatoon 3 プライベートマッチ", "start": since,
               "large_image": PRIVATE_ICON, "large_text": "プライベートマッチ"}
        return _finish(kw), "🎮 プライベートマッチ"

    # 対戦系: 太字の行 = 「Splatoon 3 ガチヤグラ」、2行目 = モード、3行目 = ステージ
    details = "レギュラーマッチ" if rot.title == rot.rule else rot.title  # ナワバリで同じ言葉が2回出ないように
    state = " / ".join(s.name for s in rot.stages) or None
    head = "待機中｜" if mode is None else "Splatoon 3 "
    kw |= {"name": f"{head}{rot.rule or rot.title}", "details": details, "state": state, "start": since}
    # 大きい画像 = ステージ (2枚目を small_image にすると小さい丸に切り抜かれて変)、右下の小さい丸 = ルールのアイコン
    if rot.stages:
        kw |= {"large_image": rot.stages[0].image, "large_text": state}
    icon = RULE_ICONS.get(rot.rule_id or "")
    if icon:
        kw |= {"small_image": icon, "small_text": rot.rule}
    return _finish(kw), f"🎮 {title_line(rot)}" + (f"｜{state}" if state else "")


def title_line(rot: Rotation) -> str:
    """「Xマッチ｜ガチヤグラ」。ナワバリのようにルール名=モード名なら重複させない。"""
    if rot.rule and rot.rule not in rot.title:
        return f"{rot.title}｜{rot.rule}"
    return rot.title


def _finish(kw: dict) -> dict:
    out = {}
    for k, v in kw.items():
        if v is None:
            continue
        out[k] = _clip(v) if isinstance(v, str) and k not in ("large_image", "small_image") else v
    return out
