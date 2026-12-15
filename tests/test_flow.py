"""快进时间，跑一遍完整生命周期。运行：uv run python -m unittest -v"""
import time
import unittest

from app import config
from app import messages as M
from app.linkparse import parse
from app.service import decide, handle_text
from app.store import Store

DOUYIN = (
    "7.43 复制打开抖音，看看【小王求职记的作品】大厂产品经理面试必问的 10 个问题 # 求职 # 产品经理 "
    "https://v.douyin.com/iRNBho6u/ yGm:/ x@G.ip 01/08"
)
XHS = (
    "后端转产品｜我的三个月面试复盘 发布了一篇小红书笔记，快来看吧！ 😆 6Ubc9V2EzQlCbJ1 😆 "
    "http://xhslink.com/a/AbCdEfG，复制本条信息，打开【小红书】App查看精彩内容！"
)


class LinkParseTest(unittest.TestCase):
    def test_douyin(self):
        p = parse(DOUYIN)
        self.assertEqual(p.platform, "抖音")
        self.assertEqual(p.url, "https://v.douyin.com/iRNBho6u/")
        self.assertTrue(p.title.startswith("大厂产品经理面试必问"), p.title)

    def test_xhs(self):
        p = parse(XHS)
        self.assertEqual(p.platform, "小红书")
        self.assertEqual(p.url, "http://xhslink.com/a/AbCdEfG")
        self.assertEqual(p.title, "后端转产品｜我的三个月面试复盘")

    def test_no_link(self):
        self.assertIsNone(parse("今天天气不错"))


class LifecycleTest(unittest.TestCase):
    def setUp(self):
        config.EXPIRE_SECONDS = 0  # 一收藏就到期
        config.GRACE_SECONDS = 3600
        self.s = Store(":memory:")
        self.ch, self.chat = "test", "c1"

    def _ask(self):
        due = self.s.due_items(self.ch, now=time.time() + 1)
        self.assertEqual(len(due), 1)
        self.s.mark_asking(due[0].id, "msg-1")
        return self.s.get(due[0].id)

    def test_full_escalation(self):
        r = handle_text(self.s, self.ch, self.chat, DOUYIN)
        self.assertIn("收下了", r.text)
        # 重复收藏
        self.assertIn("已经存过", handle_text(self.s, self.ch, self.chat, DOUYIN).text)

        # 第 1 次追问：5 秒解锁，直接留下
        item = self._ask()
        self.assertEqual(item.unlock_seconds, 5)
        out = decide(self.s, item.id, self.chat, "keep")
        self.assertTrue(out.final)
        self.assertEqual(out.item.keep_count, 1)

        # 第 2 次：30 秒解锁，文案升级
        item = self._ask()
        self.assertEqual(item.unlock_seconds, 30)
        self.assertIn("放过它一次", M.prompt(item))
        decide(self.s, item.id, self.chat, "keep")

        # 第 3 次：必须写理由
        item = self._ask()
        out = decide(self.s, item.id, self.chat, "keep")
        self.assertTrue(out.ask_reason)
        r = handle_text(self.s, self.ch, self.chat, "下周面字节要用")
        self.assertIsNotNone(r.kept_item)
        self.assertEqual(r.kept_item.keep_count, 3)

        # 第 4 次：引用上次理由，然后看完归档
        item = self._ask()
        self.assertIn("下周面字节要用", M.prompt(item))
        out = decide(self.s, item.id, self.chat, "done")
        self.assertIn("拖了 3 次", out.text)
        # 已处理的按钮再点无效
        self.assertIn("处理过", decide(self.s, item.id, self.chat, "drop").text)

    def test_silence_means_expire(self):
        handle_text(self.s, self.ch, self.chat, XHS)
        item = self._ask()
        self.assertEqual(self.s.overdue_asks(self.ch), [])
        overdue = self.s.overdue_asks(self.ch, now=time.time() + 3601)
        self.assertEqual([i.id for i in overdue], [item.id])
        self.s.expire(item.id)
        st = self.s.stats(self.ch, self.chat)
        self.assertEqual(st["expired"], 1)
        self.assertIn("看完率：0%", M.stats_text(st))

    def test_other_chat_cannot_touch(self):
        handle_text(self.s, self.ch, self.chat, XHS)
        item = self._ask()
        self.assertIn("处理过", decide(self.s, item.id, "intruder", "done").text)
        self.assertEqual(self.s.get(item.id).status, "asking")

    def test_categories_archive_and_cards(self):
        from app.channels import feishu_cards as C

        r1 = handle_text(self.s, self.ch, self.chat, DOUYIN)
        r2 = handle_text(self.s, self.ch, self.chat, XHS)
        self.assertIsNotNone(r1.saved_item)
        self.assertIsNotNone(r2.saved_item)

        cats = self.s.list_categories(self.ch, self.chat)
        self.assertEqual(cats, config.DEFAULT_CATEGORIES)

        # 给第一条打分类，第二条保持未分类
        self.s.set_category(r1.saved_item.id, self.chat, "面经")
        counts = dict(self.s.category_counts(self.ch, self.chat))
        self.assertEqual(counts["面经"], 1)
        self.assertEqual(counts["__none__"], 1)

        # 按分类筛选
        self.assertEqual(len(self.s.list_open(self.ch, self.chat, "面经")), 1)
        self.assertEqual(len(self.s.list_open(self.ch, self.chat, "__none__")), 1)

        # 列表里直接点「看完了」（即使还没到 asking）
        out = decide(self.s, r1.saved_item.id, self.chat, "done", allow_active=True)
        self.assertEqual(out.item.status, "archived")
        self.assertEqual(len(self.s.list_archived(self.ch, self.chat)), 1)

        # 确认所有卡片都能正常生成 JSON 2.0
        for card in (
            C.saved_card(r2.saved_item, cats),
            C.list_card(self.s.list_open(self.ch, self.chat)),
            C.categories_card(self.s.category_counts(self.ch, self.chat)),
            C.archived_card(self.s.list_archived(self.ch, self.chat)),
            C.stats_card(self.s.stats(self.ch, self.chat)),
        ):
            self.assertEqual(card["schema"], "2.0")
            self.assertIn("elements", card["body"])

        # 用户 <-> 会话映射
        self.s.bind_user(self.ch, "ou_123", self.chat)
        self.assertEqual(self.s.chat_for_user(self.ch, "ou_123"), self.chat)

    def test_douyin_digest_in_third_prompt(self):
        from app import douyin

        self.assertEqual(
            douyin.extract_video_id("https://www.douyin.com/video/7321456789012345678?from=share"),
            "7321456789012345678",
        )
        self.assertEqual(
            douyin._deep_find_text({"nested": [{"high_quality_text": "这是逐字稿内容"}]}),
            "这是逐字稿内容",
        )
        r = handle_text(self.s, self.ch, self.chat, DOUYIN)
        self.s.set_transcript(r.saved_item.id, "原始逐字稿")
        self.s.set_summary(r.saved_item.id, "核心结论：先写简历再投递。")
        # 模拟续命 2 次 → 第 3 次追问文案应带 30 秒精华版
        self.s.keep(r.saved_item.id)
        self.s.keep(r.saved_item.id)
        item = self.s.get(r.saved_item.id)
        self.assertIn("30 秒精华版", M.prompt(item))
        self.assertIn("核心结论：先写简历再投递。", M.prompt(item))

    def test_douyin_favorites_parse_and_kv(self):
        from app import douyin

        raw = {
            "data": {
                "ItemIds": [7321456789012345678, 7321456789012349999],
                "Items": [
                    {
                        "ItemInfo": {
                            "BaseInfo": {
                                "Id": 7321456789012345678,
                                "ItemTitle": "大厂产品经理面试高频题",
                            },
                            "ShareInfo": {
                                "Url": "https://www.douyin.com/video/7321456789012345678?region=CN",
                            },
                        }
                    }
                ],
            }
        }
        items = [douyin._parse_favorite(x) for x in douyin._extract_favorite_list(raw)]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].url, "https://www.douyin.com/video/7321456789012345678")
        self.assertEqual(items[0].title, "大厂产品经理面试高频题")
        self.assertEqual(douyin._extract_item_ids(raw), ["7321456789012345678", "7321456789012349999"])

        saved, dup = self.s.save_direct(self.ch, self.chat, items[0].url, "抖音", items[0].title)
        self.assertFalse(dup)
        _, dup2 = self.s.save_direct(self.ch, self.chat, items[0].url, "抖音", items[0].title)
        self.assertTrue(dup2)

        self.s.kv_set("douyin_chat_id", self.chat)
        self.assertEqual(self.s.kv_get("douyin_chat_id"), self.chat)

    def test_bilibili_helpers(self):
        from app import bilibili

        self.assertEqual(
            bilibili.extract_bvid("https://www.bilibili.com/video/BV1xx411c7mD/?spm=123"),
            "BV1xx411c7mD",
        )
        signed = bilibili._sign_wbi({"bvid": "BV1xx411c7mD", "cid": 12345}, "a" * 32)
        self.assertIn("w_rid", signed)
        self.assertIn("wts", signed)
        self.assertEqual(len(signed["w_rid"]), 32)

    def test_xhs_helpers_and_accounts_card(self):
        from app import xhs
        from app.channels import feishu_cards as C

        ck = xhs.parse_cookie_str("a1=abc; web_session=xyz123; foo=bar")
        self.assertEqual(ck["a1"], "abc")
        self.assertEqual(ck["web_session"], "xyz123")
        note = xhs._parse_note({"note_id": "65a1b2c3", "display_title": "秋招复盘", "xsec_token": "tok"})
        self.assertEqual(note.url, "https://www.xiaohongshu.com/explore/65a1b2c3")
        self.assertEqual(note.title, "秋招复盘")
        card = C.accounts_card(True, True, False)
        self.assertEqual(card["schema"], "2.0")


if __name__ == "__main__":
    unittest.main()
