"""APIキーなしで、全部署の動作と規約ルールを確認するテスト。"""
from datetime import datetime, timezone
from pathlib import Path

import yaml

from bot import posts
from bot.amazon import MockClient
from bot.compliance import check_sns_text
from bot.config import ROOT, load_config
from bot.editorial import PostedLog, select_deals
from bot.site import build_site

NOW = datetime(2026, 10, 10, 3, 7, tzinfo=timezone.utc)


def _deals(cfg):
    client = MockClient(ROOT / "fixtures" / "search_sample.json")
    out = []
    for kw in cfg["research"]["keywords"]:
        for d in select_deals(client.search_items(kw, cfg["research"]), cfg, NOW):
            d.category = posts.category_of(kw)
            out.append(d)
    return out


def test_filters_follow_config():
    cfg = load_config()
    deals = _deals(cfg)
    assert deals, "サンプルからセール商品が1件以上選ばれるはず"
    r = cfg["research"]
    for d in deals:
        assert d.saving_percent >= r["min_saving_percent"]
        assert r["min_price_yen"] <= d.price <= r["max_price_yen"]
    assert all("サンプル4" not in d.title for d in deals), "在庫切れは除外されるはず"


def test_site_has_required_disclaimers(tmp_path):
    cfg = load_config()
    html = build_site(tmp_path, cfg, _deals(cfg), [], NOW).read_text(encoding="utf-8")
    assert "【PR】" in html
    assert "時点" in html
    assert "購入の時点でAmazon.co.jpに表示されている価格" in html
    assert "アマゾンジャパン合同会社" in html
    assert "Amazonアソシエイト・プログラムに参加" in html


def test_x_drafts_are_compliant_and_capped(tmp_path):
    cfg = load_config()
    log = PostedLog(tmp_path / "posted.json")
    created = posts.make_x_drafts(_deals(cfg), cfg, log, NOW, tmp_path)
    assert 0 < len(created) <= cfg["publishing"]["x"]["max_posts_per_day"]
    cats = set()
    for p in created:
        d = yaml.safe_load(p.read_text(encoding="utf-8"))
        assert d["compliance_errors"] == [], d
        assert d["approved"] is False  # 初期設定では人の承認が必要
        cats.add(d["category"])
    assert len(cats) == len(created), "1日の投稿でカテゴリが重複しない"
    # 同日にもう一度走らせても上限を超えない
    again = posts.make_x_drafts(_deals(cfg), cfg, log, NOW, tmp_path)
    assert len(created) + len(again) <= cfg["publishing"]["x"]["max_posts_per_day"]


def test_compliance_blocks_bad_text():
    assert check_sns_text("レディース靴が安い", "x")                     # PRなし
    assert check_sns_text("【PR】今なら30%OFF ￥3,980", "x")             # 価格・割引率
    assert check_sns_text("【PR】最安値のブーツ", "x")                   # 景表法リスク
    assert check_sns_text("【PR】秋のブーツがセール対象です", "x") == []


def test_story_image_has_no_product_data(tmp_path):
    cfg = load_config()
    p = posts.make_story_image(_deals(cfg), cfg, NOW, tmp_path)
    assert p and p.exists() and p.stat().st_size > 10_000


def test_feed_content_and_schedule(tmp_path):
    from datetime import datetime, timezone
    from bot import feed
    from bot.compliance import check_info_text
    cfg = load_config()
    posts_ = feed.load_posts(ROOT / "content" / "feed.yaml")
    assert len({p["id"] for p in posts_}) == len(posts_), "idが重複していない"
    for p in posts_:
        assert check_info_text(feed.caption_of(p)) == [], p["id"]
        if p.get("pr"):
            assert "PR" in feed.caption_of(p)
        assert 1 <= len(p["slides"]) <= 10
    counts = feed.render_all(posts_[:2], tmp_path, cfg)
    assert all((tmp_path / "feed" / pid / "1.jpg").exists() for pid in counts)
    for p in posts_:
        p["approved"] = True
    log = feed.FeedLog(tmp_path / "feed_posted.json")
    wed_21 = datetime(2026, 10, 14, 12, 0, tzinfo=timezone.utc)   # 水曜 21:00 JST
    wed_10 = datetime(2026, 10, 14, 1, 0, tzinfo=timezone.utc)    # 水曜 10:00 JST
    thu_21 = datetime(2026, 10, 15, 12, 0, tzinfo=timezone.utc)   # 木曜
    assert feed.next_due(posts_, log, cfg, wed_10) is None
    assert feed.next_due(posts_, log, cfg, thu_21)["id"] == "pr-autumn-bags", "日付指定の投稿は曜日に関係なく出る"
    thu_other = datetime(2026, 10, 22, 12, 0, tzinfo=timezone.utc)   # 日付指定のない木曜（前日の水曜は未投稿）
    assert feed.next_due(posts_, log, cfg, thu_other)["id"] == posts_[0]["id"], "前日の取りこぼしは翌日に救済"
    tue_03 = datetime(2026, 10, 12, 18, 0, tzinfo=timezone.utc)      # 火曜 3:00 JST
    tue_09 = datetime(2026, 10, 13, 0, 0, tzinfo=timezone.utc)       # 火曜 9:00 JST
    tue_21 = datetime(2026, 10, 13, 12, 0, tzinfo=timezone.utc)
    assert feed.next_due(posts_, log, cfg, tue_03) is None, "深夜は投稿しない"
    assert feed.next_due(posts_, log, cfg, tue_09)["id"] == posts_[0]["id"], "月曜分を火曜の朝に救済"
    mon_log = feed.FeedLog(tmp_path / "mon.json")
    mon_log.mark("x", "m0", datetime(2026, 10, 12, 11, 30, tzinfo=timezone.utc))  # 月曜 20:30 に投稿済み
    assert feed.next_due(posts_, mon_log, cfg, tue_21) is None, "月曜に出ていれば火曜は何もしない"
    sat_lost = datetime(2026, 10, 19, 13, 0, tzinfo=timezone.utc)    # 月曜 22:00：10/17 の日付指定は2日前なので救済しない
    assert feed.next_due([p for p in posts_ if p.get("date") and str(p["date"]) <= "2026-10-17"], feed.FeedLog(tmp_path / "y.json"), cfg, sat_lost) is None
    first = feed.next_due(posts_, log, cfg, wed_21)
    assert first["id"] == posts_[0]["id"]
    log.mark(first["id"], "m1", wed_21)
    assert feed.next_due(posts_, log, cfg, wed_21) is None, "1日1件まで"
    fri = datetime(2026, 10, 16, 12, 0, tzinfo=timezone.utc)
    assert feed.next_due(posts_, log, cfg, fri)["id"] == posts_[1]["id"]
    posts_[0]["approved"] = False
    assert feed.next_due(posts_[:1], feed.FeedLog(tmp_path / "x.json"), cfg, wed_21) is None, "未承認は投稿しない"


def test_feed_remaining_stock(tmp_path):
    from bot import feed
    now = datetime(2026, 12, 1, 3, 0, tzinfo=timezone.utc)   # 12/1 12:00 JST
    posts_ = [
        {"id": "a", "approved": True},
        {"id": "b", "approved": True},
        {"id": "c", "approved": False},
        {"id": "d", "approved": True, "date": "2026-11-30"},   # 前日分：翌日の救済で出るので数える
        {"id": "e", "approved": True, "date": "2026-11-29"},   # 2日前：もう出ないので数えない
        {"id": "f", "approved": True, "date": "2026-12-28"},
    ]
    log = feed.FeedLog(tmp_path / "s.json")
    log.mark("a", "m1", now)
    assert [p["id"] for p in feed.remaining_stock(posts_, log, now)] == ["b", "d", "f"]


def test_feed_forced(tmp_path):
    import pytest
    from bot import feed
    now = datetime(2027, 1, 2, 1, 0, tzinfo=timezone.utc)   # 土曜 10:00 JST・投稿済みの日
    posts_ = [{"id": "a", "approved": True}, {"id": "b", "approved": True}, {"id": "c", "approved": False}]
    log = feed.FeedLog(tmp_path / "f.json")
    log.mark("a", "m1", now)
    assert feed.forced(posts_, log, "b")["id"] == "b", "1日1件・曜日に関係なく出せる"
    for bad in ("a", "c", "zzz"):
        with pytest.raises(SystemExit):
            feed.forced(posts_, log, bad)


def test_bgm_length_and_not_silent(tmp_path):
    import wave
    import numpy as np
    from bot.bgm import make_bgm
    p = make_bgm(14.4, tmp_path / "b.wav")
    with wave.open(str(p)) as w:
        assert abs(w.getnframes() / w.getframerate() - 14.4) < 0.01
        a = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
    assert np.abs(a).max() > 10000, "BGMが無音になっていない"


def test_hook_style_plan():
    from bot import feed
    post = {"id": "x", "style": "hook", "hook": "問いかけ", "slides": [
        {"type": "cover", "title": ["t"]},
        {"type": "point", "num": "01", "heading": "h1", "body": "b"},
        {"type": "rows", "heading": "r", "rows": [["a", "b", "c"]]},
        {"type": "point", "num": "03", "heading": "h3", "body": "b"},
        {"type": "point", "num": "04", "heading": "h4", "body": "b"},
        {"type": "closing", "title": "c"}]}
    slides, durs = feed.reel_plan(post)
    assert [s["type"] for s in slides] == ["hook", "point", "rows", "point", "closing"], "表紙を問いかけに替え、要点は3枚まで"
    assert slides[1]["compact"] is True
    assert durs == [1.5, 2.5, 2.5, 2.5, 1.5]
    assert feed.reel_seconds(post) == 10.9
    assert feed.reel_seconds({**post, "style": None}) == 21.4


def test_ab_report_rules():
    from datetime import date
    from bot import abtest
    posts, posted, insights = [], {}, {}
    # 7組：Bが6組で勝つ
    for k in range(7):
        for arm, reach in (("A", 5), ("B", 20 if k < 6 else 1)):
            pid = f"p{k}{arm}"
            day = date(2027, 1, 11 + 2 * k + (arm == "B"))
            posts.append({"id": pid, "ab_pair": k + 1, "date": day.isoformat(), "style": "hook" if arm == "B" else "standard",
                          "hook": "q", "slides": [{"type": "cover", "title": ["t"]}, {"type": "point", "num": "1", "heading": "h", "body": "b"},
                                                  {"type": "closing", "title": "c"}]})
            posted[pid] = {"posted_at": f"{day.isoformat()}T20:05+09:00", "media_id": "m"}
            snap_day = date.fromordinal(day.toordinal() + 4).isoformat()
            insights.setdefault(snap_day, {"posts": {}})["posts"][pid] = {"reach": reach, "ig_reels_avg_watch_time": 3000}
    ready, body = abtest.build(posts, posted, insights, date(2027, 1, 28))
    assert ready and "B（フック型）を採用" in body and "6 / 7組" in body
    d20 = "2027-01-20"   # 1/20時点：それまでの投稿と記録だけがある
    ready, _ = abtest.build(posts, {k: v for k, v in posted.items() if v["posted_at"][:10] <= d20},
                            {k: v for k, v in insights.items() if k <= d20}, date(2027, 1, 20))
    assert not ready, "記録がそろうまでは判定しない"
    for k in range(3):   # 3組をBの負けにすると不採用
        insights[date(2027, 1, 16 + 2 * k).isoformat()]["posts"][f"p{k}B"]["reach"] = 0
    _, body = abtest.build(posts, posted, insights, date(2027, 1, 28))
    assert "延長" in body or "不採用" in body
