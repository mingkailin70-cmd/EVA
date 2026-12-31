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

    def test_unreceipted_reminder_results_across_stream_boundaries(self):
        for user, answer in [
            ("设一个提醒", "提醒设置成功。"),
            ("设个闹钟", "闹钟已经设好了！"),
            ("修改提醒", "已帮您把明早的提醒调整到九点。"),
            ("取消它", "好的，已取消。"),
            ("继续", "我已经帮你更新好了。"),
            ("请修改时间", "您的提醒时间已改为明天。"),
            ("写段通知，然后取消提醒", "提醒已取消。"),
            ("请改期", "已改到下午。"),
            ("请改时间", "我已把你的提醒时间从八点改到九点。"),
            ("取消", "我帮你把提醒取消了。"),
            ("请取消提醒", "取消提醒成功。"),
        ]:
            for split in range(len(answer)+1):
                diag = {}
                got = "".join(guarded_answer([answer[:split], answer[split:]], user, {}, diag, {}))
                self.assertEqual(got, NO_ACTION, (answer, split))
                self.assertEqual(diag.get("failure"), "unsupported_action")

    def test_reminder_examples_negation_and_instructions(self):
        for user, answer in [
            ("修改提醒", "尚未修改提醒，请先确认。"),
            ("继续", "提醒时间没有改动。"),
            ("如何取消", "已设置的提醒可以在这里取消。"),
            ("说明", "提醒设置成功后才会显示。"),
            ("解释", "已取消的提醒不会再响。"),
            ("翻译：提醒已取消。", "提醒已取消。"),
            ("用户说了什么", "原话是「提醒设置成功」。"),
            ("讲解", "取消提醒时需要确认。"),
            ("说明", "已帮你把提醒的内容整理成草稿，尚未添加。"),
        ]:
            self.assertEqual("".join(guarded_answer(iter(answer), user, {}, {}, {})), answer)
