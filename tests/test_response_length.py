import unittest
from threading import Event

from response_length import limit,enforce


class Length(unittest.TestCase):
    def test_scope(self):
        self.assertEqual(limit("请用20字以内回答，讲讲原因"),20)
        self.assertEqual(limit("压缩「限10字，特别说明」，全文不超过 25 字。"),25)
        for text in ("请解释字数不超过10字的规定","请翻译：“这一行，限5字”","限3字，作答，限6字","写个大纲","每天最多10个字"):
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
