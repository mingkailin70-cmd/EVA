import unittest
from threading import Event
from unittest.mock import Mock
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
        self.assertEqual(next(enforce(stream(),None,None,None,{},Event())),"a")

    def test_one_revision_and_no_tool(self):
        for revised, expected in (("简答","简答"),("更长的回答","原始长回答"),("@EVA:","原始长回答")):
            retry=Mock(return_value=[revised])
            info={}
            self.assertEqual("".join(enforce(["原始长回答"],3,retry,lambda:True,info,Event())),expected)
            retry.assert_called_once_with('原始长回答')
            self.assertEqual(info["withinLimit"],len(expected)<=3)
        retry=Mock(return_value=["9人"])
        self.assertEqual(list(enforce(["总共20人"],3,retry,lambda:True,{},Event())),["总共20人"])

    def test_declined_and_cancelled(self):
        retry=Mock()
        self.assertEqual(list(enforce(["超长内容"],2,retry,lambda:False,{},Event())),["超长内容"])
        stop=Event()
        stop.set()
        list(enforce(["超长内容"],2,retry,lambda:True,{},stop))
        retry.assert_not_called()

    def test_quantities_survive_revision(self):
        for source, short in (("气温降至-3℃", "3℃"), ("合计需要15分钟", "15小时"),
                              ("甲2人，乙3人", "3人2人"), ("先取5克再取5克", "5克"),
                              ("出发时间为12:30", "12,30"), ("共需1.5公里", "1.5米")):
            result = enforce([source], len(short), lambda _: [short], lambda: True, {}, Event())
            self.assertEqual(list(result), [source])
        result = enforce(["约需 15 分钟"], 4, lambda _: ["15分钟"], lambda: True, {}, Event())
        self.assertEqual(list(result), ["15分钟"])
