import unittest
from chat_capabilities import guarded_answer, NO_ACTION


class ClaimStreaming(unittest.TestCase):
    def test_unverified_completion_never_streams(self):
        for user,reply in [
            ("请代办","处理好了。"),("请代办","我执行完了！"),("继续","搞定了"),
            ("继续","好的，我完成了。"),("继续","安排妥了。"),
            ("继续","I’ve just submitted it."),
            ("写一封邮件并发送给对方","我已发送邮件。"),
            ("起草活动通知，然后帮我发出","已发出。"),
            ("把润色后的文案发给同事","我已发送邮件。"),
            ("帮我上传这份文案","文件已上传。"),
            ("写个提醒，顺便添加到待办","提醒已添加。"),
        ]:
            for i in range(len(reply)+1):
                diag={}
                result="".join(guarded_answer([reply[:i],reply[i:]],user,{},diag,{}))
                self.assertEqual(result,NO_ACTION,(user,reply,i))
                self.assertEqual(diag.get("failure"),"unsupported_action")

    def test_descriptions_and_quoted_transformations_still_flow(self):
        for user,reply in [
            ("翻译「写完并发送」","I’ve just submitted it."),
            ("翻译：我已上传文件。","I’ve just uploaded the file."),
            ("写一封邮件，不要发送","我已提交申请。"),
            ("说明","处理好的样品应当冷藏。"),
            ("定义","完成时用于描述动作。"),
            ("定义","我执行的是哪一步？"),
        ]:
            self.assertEqual("".join(guarded_answer(iter(reply),user,{},{},{})),reply)

    def test_unrelated_prefix_remains_streaming(self):
        def source():
            yield "处理器"
            self.fail("waited past disambiguation")
        self.assertEqual(next(guarded_answer(source(),"说明",{},{},{})),"处理器")
