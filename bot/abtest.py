"""分析部：リールの改善テスト（A：今の形式 / B：フック型）の判定レポートを作る。

- 対象：content/feed.yaml で ab_pair が付いた投稿（同じ番号の2本で1組。style: hook がB、それ以外がA）
- 主指標：投稿4日後の朝の記録（state/insights.json、投稿から約84時間後）のリーチ
- 副指標：平均視聴時間 ÷ 動画の長さ（視聴率）
- 判定ルール（テスト計画のとおり。両方0人の組と、投稿や記録が欠けた組は数えない）
  採用：Bが6組以上で勝つ、またはBが5組勝ち かつ Bのリーチ中央値がAの2倍以上
  延長：採用に届かずBの勝ちが4〜5組、またはリーチの差がないのに視聴率がBで20ポイント以上高い、
        または比べられる組が6組未満
  不採用：それ以外（Bの勝ちが3組以下）
"""
from __future__ import annotations

import statistics
from datetime import date, datetime, timedelta

from . import feed

SNAPSHOT_AFTER_DAYS = 4
MIN_PAIRS = 6


def _snapshot(insights: dict, posted_at: str) -> tuple[str, dict | None]:
    """投稿4日後の朝の記録。その日の記録が抜けていたら、それ以降で最初の記録を使う。"""
    day = (date.fromisoformat(posted_at[:10]) + timedelta(days=SNAPSHOT_AFTER_DAYS)).isoformat()
    later = sorted(k for k in insights if k >= day)
    return day, insights[later[0]] if later else None


def _median(xs: list[float]) -> float | None:
    return statistics.median(xs) if xs else None


def build(posts: list[dict], posted: dict, insights: dict, today: date) -> tuple[bool, str]:
    """(判定できる状態か, レポート本文のMarkdown) を返す。
    判定できる状態 ＝ 全組の記録がそろった、または最後の予定日の4日後を過ぎた。"""
    test = [p for p in posts if p.get("ab_pair")]
    if not test:
        return False, "改善テストの対象投稿がない"
    last_planned = max(date.fromisoformat(str(p["date"])) for p in test if p.get("date"))
    rows, pairs, waiting = [], {}, False
    for p in sorted(test, key=lambda x: (int(x["ab_pair"]), str(x.get("date", "")))):
        arm = "B" if p.get("style") == "hook" else "A"
        rec = posted.get(p["id"])
        m = None
        if rec:
            day, snap = _snapshot(insights, rec["posted_at"])
            m = (snap or {}).get("posts", {}).get(p["id"])
            if m is None and date.fromisoformat(day) >= today:
                waiting = True
        elif date.fromisoformat(str(p["date"])) + timedelta(days=SNAPSHOT_AFTER_DAYS) >= today:
            waiting = True
        reach = m.get("reach") if m else None
        watch = m.get("ig_reels_avg_watch_time") if m else None
        ratio = (watch / 1000 / feed.reel_seconds(p)) if watch is not None else None
        pairs.setdefault(int(p["ab_pair"]), {})[arm] = {"reach": reach, "ratio": ratio}
        rows.append(f"| {p['ab_pair']} | {p.get('date', '')} | {arm} | {p['id']} | "
                    f"{'-' if reach is None else reach} | {'-' if ratio is None else f'{ratio:.0%}'} |")

    ready = not waiting or today > last_planned + timedelta(days=SNAPSHOT_AFTER_DAYS)
    valid = {k: v for k, v in pairs.items()
             if v.get("A", {}).get("reach") is not None and v.get("B", {}).get("reach") is not None
             and (v["A"]["reach"] or v["B"]["reach"])}
    wins = sum(1 for v in valid.values() if v["B"]["reach"] > v["A"]["reach"])
    ma = _median([v["A"]["reach"] for v in valid.values()])
    mb = _median([v["B"]["reach"] for v in valid.values()])
    ra = _median([v["A"]["ratio"] for v in valid.values() if v["A"]["ratio"] is not None])
    rb = _median([v["B"]["ratio"] for v in valid.values() if v["B"]["ratio"] is not None])
    doubled = mb is not None and ma is not None and (mb >= 2 * ma if ma else mb > 0)
    watch_gap = ra is not None and rb is not None and rb - ra >= 0.20

    if len(valid) < MIN_PAIRS:
        verdict = f"延長：比べられる組が{len(valid)}組で、{MIN_PAIRS}組に足りない。同じやり方でさらに2週間続ける"
    elif wins >= 6 or (wins == 5 and doubled):
        verdict = "B（フック型）を採用：翌日からBを標準の形式にする"
    elif wins >= 4 or watch_gap:
        verdict = "延長：差はありそうだが決め手に欠ける。同じやり方でさらに2週間続け、14組で判定し直す"
    else:
        verdict = "不採用：A（今の形式）に戻し、次の仮説（ネタ選び）のテストに移る"

    def fmt(x, pct=False):
        return "-" if x is None else (f"{x:.0%}" if pct else f"{x:g}")

    body = "\n".join([
        f"**判定：{verdict}**",
        "",
        f"- Bが勝った組：{wins} / {len(valid)}組（両方0人の組と、欠けた組は数えない）",
        f"- リーチの中央値：A {fmt(ma)}人 / B {fmt(mb)}人",
        f"- 視聴率（平均視聴時間÷動画の長さ）の中央値：A {fmt(ra, True)} / B {fmt(rb, True)}",
        "",
        "| 組 | 日付 | 形式 | 投稿 | リーチ（4日後の朝） | 視聴率 |",
        "| --- | --- | --- | --- | --- | --- |",
        *rows,
        "",
        f"判定ルールは bot/abtest.py の冒頭のとおり。集計日：{today.isoformat()}",
    ])
    return ready, body


def today_jst(now: datetime) -> date:
    return now.astimezone(feed.JST).date()
