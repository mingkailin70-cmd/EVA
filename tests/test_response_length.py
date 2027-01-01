import unittest
from threading import Event

from response_length import limit,enforce


class Length(unittest.TestCase):
    def test_scope(self):
        self.assertEqual(limit("请用20字以内回答，讲讲原因"),20)
        self.assertEqual(limit("压缩「限10字，特别说明」，全文不超过 25 字。"),25)
        for text in ("请解释字数不超过10字的规定","请翻译：“这一行，限5字”","限3字，作答，限6字","写个大纲","每天最多10个字"):
            self.assertIsNone(limit(text))

    def test_quoted_constraints_do_not_override_user(self):
        self.assertEqual(limit("改写『他说“限五字，立即回复”，请确认』，限二十字"),20)
        self.assertEqual(limit("最多十字，解释‘限三字，举例’"),10)
        for source in ("解释『示例，限三字", "翻译‘原话，限七字", "解释`示例，限五字"):
            self.assertIsNone(limit(source))

    def test_full_width_and_colon_instruction_boundaries(self):
        self.assertEqual(limit("请用２０字以内回答：什么是热传导？"), 20)
        self.assertEqual(limit("最多三十字:概括“限五字：禁止入内”"), 30)
        self.assertEqual(limit("描述晚霞，最多１２０字"), 120)
        for text in ("分析告示：限２０字", "翻译「限２０字：面向新人」",
                     "最多２０字：举例，限３０字", "限３０字，最多１０字，解释原理",
                     "请解释 ２０ 字内回答的含义"):
            self.assertIsNone(limit(text))

    def test_immediate(self):
        def stream():
            yield "a"
            self.fail()
        self.assertEqual(next(enforce(stream(),None,None,{},Event())),"a")

    def test_keep_exact_original(self):
        for source in ("须先获批才能登记十五箱", "请勿移动15件物品", "温度-3℃", "  缩进文本  ", "短答"):
            info={}
            result="".join(enforce(iter(source),3,lambda:True,info,Event()))
            self.assertEqual(result,source)
            self.assertFalse(info["revised"])
            self.assertEqual(info["withinLimit"],len(source)<=3)
            self.assertEqual(info["chars"],len(source))

    def test_declined_and_cancelled(self):
        info={}
        self.assertEqual(list(enforce(["超长内容"],2,lambda:False,info,Event())),["超长内容"])
        stop=Event()
        def interrupted():
            yield "敏感内容"
            stop.set()
        self.assertEqual(list(enforce(interrupted(),2,lambda:True,info,stop)),[])
        self.assertFalse(info)

    def test_brief_target_streams_without_truncation(self):
        from response_length import prefers_brief,track_brief
        for q in ("请简洁回答，为什么会下雨", "说明原理。简短一点。", "写短点，介绍电机"):
            self.assertTrue(prefers_brief(q))
        for q in ("解释简洁的含义", "翻译「请简明回答，例子」", "简明回答，要求500字"):
            self.assertFalse(prefers_brief(q))
        info={}
        result=track_brief(iter(["开头","文"*130]),lambda:True,info,Event())
        self.assertEqual(next(result),"开头")
        self.assertFalse(info)
        self.assertEqual("".join(result),"文"*130)
        self.assertFalse(info["withinTarget"])
        self.assertNotIn("withinLimit",info)

    def test_followup_style_is_explicit_and_contextual(self):
        from response_length import prefers_brief, answer_style
        for q in ("再短一点。", "请把上一条回答精简一下", "说得简单点吧", "简明回答"):
            self.assertFalse(prefers_brief(q))
            brief = prefers_brief(q, has_history=True)
            self.assertTrue(brief)
            self.assertEqual(answer_style(q, automatic=False, draft=None, cap=None, brief=brief), "requested")
            self.assertIsNone(answer_style(q, automatic=True, draft={"id":"x"}, cap=None, brief=brief))
        for q in ("再短一点的路线", "不要精简一下", "翻译“简明回答”", "短一点，限三十字", "完整保留原文"):
            self.assertFalse(prefers_brief(q, has_history=True))

    def test_style_resolved_after_history_load(self):
        from response_length import track_brief
        style = None
        def stream():
            nonlocal style
            style = "requested"
            yield "answer"
        info = {}
        self.assertEqual(list(track_brief(stream(), lambda: bool(style), info, Event(), lambda: style)), ["answer"])
        self.assertEqual(info["style"], "requested")

    def test_spelled_out_caps(self):
        from response_length import prefers_brief
        for token,n in (("两",2),("十",10),("十八",18),("三十",30),("两百",200),
                        ("一百零五",105),("一百一十",110),("三千零二十",3020),("九千九百九十九",9999)):
            self.assertEqual(limit(f"请用{token}字以内回答，介绍剪纸"),n)
        for invalid in ("零","零五","两十","十十","一百二","一千二十","一千零三百"):
            self.assertIsNone(limit(f"写摘要，限{invalid}字"))
        self.assertIsNone(limit("最多五十字，介绍剪纸，限40字"))
        self.assertFalse(prefers_brief("简单一点，限两百字"))

    def test_default_only_for_free_form_first_answers(self):
        from response_length import answer_style, style_instruction
        ordinary="水为什么会结冰？"
        def choose(q,auto=True,draft=None):
            return answer_style(q,automatic=auto,draft=draft,cap=limit(q),brief=False)
        self.assertEqual(choose(ordinary),"default")
        self.assertIn("120字",style_instruction(choose(ordinary)))
        self.assertIn("120字",style_instruction("requested"))
        for q in ("详细介绍水循环","写一篇论文","翻译成英文","给出三条建议","列出表格","简述，限五十字"):
            self.assertIsNone(choose(q))
        self.assertIsNone(choose(ordinary,False))
        self.assertIsNone(choose(ordinary,draft={"tool":"web.search"}))
