import unittest
from chat_capabilities import route_stream, PendingDrafts


class ChatCapabilities(unittest.TestCase):
    def test_carried_query_respects_new_turn_catalog(self):
        from chat_capabilities import excluded_adapters, followup_input
        drafts=PendingDrafts()
        proposal=dict(tool="web.search",query="earlier query")
        token=drafts.issue("owner",proposal,1)
        entry=drafts.take_turn("owner",token)
        for user in ("翻译：please continue", "不要联网。仅讨论思路。"):
            prior=drafts.model_draft(entry,1,at=None,excluded=excluded_adapters(user))
            self.assertIsNone(prior)
            self.assertEqual(followup_input(user,prior),user)
        self.assertEqual(drafts.model_draft(entry,1,at=None,excluded={"project"}),proposal)
        self.assertIsNone(drafts.model_draft(entry,2,at=None,excluded=()))
        self.assertIsNone(drafts.take_turn("owner",token))


    def test_cancel_only_whole_request_and_preserve_newer_card(self):
        from chat_capabilities import cancels_preview
        for msg in ("取消", "请取消当前预览。", "先不用了", "算了吧", "别再搜索，取消当前操作。", "这次先作废；不用保存了"):
            self.assertTrue(cancels_preview(msg))
        for msg in ("取消是什么意思", "不要取消", "取消，换个方式", "取消明天的会议", "翻译「取消」", "别联网，换成本地查询", "取消？", "取消，不要修改标题，继续写"):
            self.assertFalse(cancels_preview(msg))
        drafts=PendingDrafts()
        token=drafts.issue("owner",dict(tool="web.search",query="local"),1)
        self.assertIsNone(drafts.take_turn("owner","old",matching_only=True))
        self.assertIsNotNone(drafts.consume("owner",token,1))

    def test_protocol_after_prose_never_becomes_an_action(self):
        text='先说明一下。\r\n\n  @EVA:{"tool":"web.search","query":"private"}'
        for chunks in ([text],list(text),["先说明一下。\n"," @E","VA:","secret"]):
            out,diagnostics={},{}
            response="".join(route_stream(chunks,out,lambda:self.fail("unexpected retry"),diagnostics))
            self.assertEqual(out,{})
            self.assertEqual(diagnostics,{"failure":"mixed_output","mixed_kind":"leading_text"})
            self.assertNotIn("@EVA",response)
            self.assertNotIn("private",response)
            self.assertIn("未执行",response)

    def test_inline_control_is_drained_at_every_split(self):
        text='已处理。@EVA:{"tool":"web.search","query":"secret"}'
        for cut in range(len(text)+1):
            proposal,diag={},{}
            source=iter([text[:cut],text[cut:],"tail"])
            answer="".join(route_stream(source,proposal,diagnostics=diag))
            self.assertEqual(list(source),[])
            self.assertFalse(proposal)
            self.assertEqual(diag,{"failure":"mixed_output","mixed_kind":"leading_text"})
            self.assertTrue(answer.endswith("未执行任何操作。"))
            self.assertNotIn("secret",answer)
            self.assertNotIn("@EVA",answer)

    def test_plain_multiline_exact(self):
        text="标题\n\n  @Eva 你好\r\n   正文\n@EV"
        self.assertEqual("".join(route_stream(iter(text),{})),text)

    def test_short_lived_unexecuted_context(self):
        now = [100]
        drafts = PendingDrafts(lambda:now[0])
        info = dict(tool="web.search", query="topic", nonce="forbidden")
        epoch = (1, "private note")
        token = drafts.issue("alice",info,epoch)
        self.assertNotIn("private note",repr(drafts.items))
        self.assertIsNone(drafts.consume("bob",token,epoch))
        self.assertEqual(drafts.consume("alice",token,epoch),dict(tool="web.search",query="topic"))
        self.assertIsNone(drafts.consume("alice",token,epoch))
        token = drafts.issue("alice",info,epoch)
        self.assertIsNone(drafts.consume("alice",token,(2,"private note")))
        self.assertIsNone(drafts.consume("alice",token,epoch))
        token = drafts.issue("alice",info,epoch,lifetime=1)
        now[0]+=1
        self.assertIsNone(drafts.consume("alice",token,epoch))

    def test_one_retry_only_after_syntax_error(self):
        from unittest.mock import Mock
        retry=Mock(return_value=['@EVA:{"tool":"plan.review","query":"今日"}'])
        data,diag={},{}
        list(route_stream(["@EVA:{"],data,retry,diag))
        retry.assert_called_once_with()
        self.assertEqual(data["tool"],"plan.review")
        self.assertEqual(diag,{"initial":"invalid_json"})
        retry.reset_mock()
        for malformed in ['{"tool":"unknown","query":"a"}','{"tool":"plan.review","query":"a","nonce":"b"}',
                          '{"tool":"plan.review","query":"a","query":"b"}',"x"*1100]:
            data={}
            list(route_stream(["@EVA:"+malformed],data,retry))
            self.assertFalse(data)
        retry.assert_not_called()

    def test_multiple_or_trailing_frames_cannot_trigger_repair(self):
        frame = '@EVA:{"tool":"tasks.list","query":"今天"}'
        for text,kind in ((frame+frame,"multiple_frames"), ("@EVA:{"+frame,"multiple_frames"),
                          ('@EVA:{"x":} 请继续',"trailing_data"), (frame+" 尾注","trailing_data"),
                          ("@EVA:说明文字","non_object_text")):
            for split in range(len(text)+1):
                source = iter([text[:split],text[split:]])
                out, diag = {}, {}
                reply = "".join(route_stream(source,out,lambda:self.fail("unexpected repair"),diag))
                self.assertFalse(out)
                self.assertEqual(diag,dict(failure="mixed_output",mixed_kind=kind))
                self.assertNotIn("tasks.list",reply)
                self.assertEqual(list(source),[])

    def test_invalid_retry_is_closed(self):
        data,diag={},{}
        reply="".join(route_stream(["@EVA:{"],data,lambda:["[]"],diag))
        self.assertFalse(data)
        self.assertIn("未执行",reply)
        self.assertEqual(diag["failure"],"schema_or_limit")

    def test_plain_immediate(self):
        def chunks():
            yield "普通"
            yield "答复"
        result = route_stream(chunks(), {})
        self.assertEqual(next(result), "普通")
        self.assertEqual(list(result), ["答复"])

    def test_every_boundary(self):
        text='  @EVA:{"tool":"web.search","query":"公示信息"}'
        for n in range(len(text)+1):
            out={}
            answer="".join(route_stream([text[:n], text[n:]],out))
            self.assertEqual(out["query"], "公示信息")
            self.assertIn("尚未执行",answer)
            self.assertNotIn("@EVA:",answer)

    def test_closed(self):
        for body in ['{}','{"tool":"x","query":"a"}','{"tool":"web.search","query":"a","confirm":true}',
                     '{"tool":"web.search","query":"a","query":"b"}','[]','{"tool":"web.search","query":"a"} trailing',
                     '{"tool":"web.search","query":"a"}'+" "*1025]:
            out={}
            answer="".join(route_stream(iter("@EVA:"+body),out))
            self.assertFalse(out)
            self.assertIn("未执行",answer)

    def test_closed_proposals_have_bounded_diagnostics(self):
        from qa.window_metrics import schema_counts
        rows=[]
        for kind,body in (
                ("scope",'{"tool":"tasks.list","query":"private"}'),
                ("query_type",'{"tool":"tasks.list","query":false}'),
                ("query_length",'{"tool":"web.search","query":"a"}'),
                ("public_url",'{"tool":"web.search","query":"https://private"}'),
                ("reminder_fields",'{"tool":"reminders.create","query":"private"}'),
                ("fields",'{"tool":"tasks.list","query":"明天","confirm":true}'),
                ("unknown_tool",'{"tool":"private","query":"今天"}'),
                ("duplicate_fields",'{"tool":"private","tool":"tasks.list","query":"今天"}'),
                ("frame_length","x"*1025)):
            proposal,diag={},{}
            reply="".join(route_stream(iter("@EVA:"+body),proposal,lambda:self.fail("retry"),diag))
            self.assertEqual(diag,dict(failure="schema_or_limit",schema_kind=kind))
            self.assertFalse(proposal)
            self.assertIn("未执行",reply)
            self.assertNotIn("private",reply)
            if kind=="scope":
                self.assertIn("今天、明天、未来7天",reply)
            rows.append(dict(diagnostics=diag))
        rows.append(dict(diagnostics=dict(failure="schema_or_limit",schema_kind="private")))
        counts=schema_counts(rows)
        self.assertEqual(sum(counts.values()),len(rows))
        self.assertEqual(counts["unknown"],1)
        self.assertNotIn("private",counts)

    def test_inline_example_is_text(self):
        text='示例 @EVA:{"tool":"plan.review","query":"日程"}'
        out={}
        self.assertEqual("".join(route_stream(iter(text),out)),text)
        self.assertFalse(out)

    def test_host_contract_boundaries(self):
        from chat_capabilities import CATALOG, checked_proposal
        for tool, spec in CATALOG.items():
            contract = spec.contract()
            self.assertEqual(contract["retry_policy"]["retries"], 0)
            self.assertTrue(contract["output_schema"]["required"])
            with self.assertRaises(ValueError):
                checked_proposal(dict(tool=tool,query="今天",contract=contract))
        for tool, query in (("web.search","x"),("web.search","https://example.org"),
                            ("web.search","a"*101),("project.search_passages","项"*81),
                            ("tasks.list","本月"),("tasks.conflicts","")):
            with self.subTest(tool=tool,query=query), self.assertRaises(ValueError):
                checked_proposal(dict(tool=tool,query=query))
        for tool, query in (("web.search","a"*100),("project.search_passages","项"*80),
                            ("tasks.list","明天"),("tasks.conflicts","未来7天")):
            self.assertEqual(checked_proposal(dict(tool=tool,query=query))["query"],query)

    def test_auto_reasoning_is_bounded(self):
        from engine import route
        from unittest.mock import Mock
        for text in ("整理成表格", "分析权衡与冲突", "hello", "12+5"):
            self.assertEqual(route(text), "off")
            for choice in ("off","low","high"):
                self.assertEqual(route(text,choice),choice)
        flag='@EVA:{"reasoning":"high"}'
        deeper=Mock(return_value=[flag])
        proposal={}
        reply="".join(route_stream(list(flag),proposal,deepen=deeper))
        deeper.assert_called_once_with()
        self.assertIn("未执行",reply)
        self.assertFalse(proposal)
        for text in (flag,flag+" extra",'@EVA:{"reasoning":"high","tool":"web.search"}'):
            self.assertIn("未执行","".join(route_stream([text],{})))
        deeper.reset_mock()
        self.assertEqual("".join(route_stream(["直接答复"],{},deepen=deeper)),"直接答复")
        deeper.assert_not_called()
        self.assertEqual("".join(route_stream([flag],{},deepen=lambda:["完整","答案"])),"完整答案")

    def test_unverified_opening_claims_drained(self):
        from chat_capabilities import guarded_answer, NO_ACTION
        for answer in ("好的，**已帮你添加提醒**。","好的，已帮你设置了明早的提醒。", "我已经发送邮件。", "提醒已添加。","您的提醒已经取消。","邮件已成功转发。","日程已修改。", "I've scheduled it."):
            for i in range(len(answer)+1):
                stream=iter([answer[:i],answer[i:],"后续内容"])
                diag,info={},{"withinLimit":True}
                text="".join(guarded_answer(stream,"请处理",{},diag,info))
                self.assertEqual(text,NO_ACTION)
                self.assertEqual(diag,{"failure":"unsupported_action"})
                self.assertFalse(info)
                self.assertEqual(list(stream),[])

    def test_streamed_descriptions_and_completion_reports(self):
        from chat_capabilities import guarded_answer, NO_ACTION
        for answer, allowed in (
            ("已发送的邮件可以在发件箱里查看。", True),
            ("已删除的文件通常在回收站里。", True),
            ("为您处理好了。邮件已发送。", False),
            ("好的，我帮你办理完毕。", False),
            ("为您处理好的文稿如下。", True),
            ("已发送的邮件已删除。", False),
        ):
            for i in range(len(answer)+1):
                diag = {}
                result = "".join(guarded_answer([answer[:i], answer[i:]], "请处理", {}, diag, {}))
                self.assertEqual(result, answer if allowed else NO_ACTION, (answer,i))
        diag = {}
        parts = list(guarded_answer(iter("已保存的文件可以查看。邮件已发送。"), "查询", {}, diag, {}))
        self.assertEqual(diag.get("failure"), "unsupported_action")
        self.assertNotIn("邮件已发送", "".join(parts))

    def test_answer_content_not_an_action(self):
        from chat_capabilities import guarded_answer
        for user,answer in (("翻译这条消息","我已发送文件。"),("写封确认邮件","已成功提交。"),
                            ("状态说明","「提醒已创建」是提示文本。"),("怎么做","我没有设置提醒。")):
            self.assertEqual("".join(guarded_answer(iter(answer),user,{},{},{})),answer)
        def stream():
            yield "我的"
            self.fail()
        self.assertEqual(next(guarded_answer(stream(),"解释",{},{},{})),"我的")

    def test_conversational_prefix_released_before_next_chunk(self):
        from chat_capabilities import guarded_answer
        for phrase in ("可以先", "好的，我们", "好处", "没问题，先", "收到，我会", "I have a", "I think"):
            def stream():
                yield from phrase
                self.fail("waited past a clear non-action prefix")
            self.assertTrue(phrase.startswith(next(guarded_answer(stream(),"说明",{},{},{}))))

    def test_daily_review_scope_bound_to_catalog(self):
        from chat_capabilities import checked_proposal, CATALOG, chat_guide, REPAIR
        for bad in ("明日","未来七天","下周","任意内容"):
            with self.assertRaises(ValueError):
                checked_proposal(dict(tool="plan.review",query=bad))
        self.assertEqual(checked_proposal(dict(tool="plan.review",query="今日"))["query"],"今天")
        for guide in (chat_guide(False),chat_guide(False,False)+REPAIR):
            for name,cap in CATALOG.items():
                if cap.choices:
                    row=next(line for line in guide.splitlines() if line.startswith(name+" "))
                    self.assertIn("、".join(cap.choices),row)

    def test_mixed_and_quoted_protocol(self):
        protocol='@EVA:{"tool":"tasks.list","query":"今天"}'
        for text in (protocol+" 其他文字","已处理，"+protocol,"已处理；"+protocol):
            diag,out={},{}
            answer="".join(route_stream(iter(text),out,lambda:self.fail("unexpected repair"),diag))
            self.assertFalse(out)
            self.assertEqual(diag.get("failure"),"mixed_output")
            self.assertNotIn("tasks.list",answer)
        for text in ("示例：\n```text\n"+protocol+"\n```","引用「文字，"+protocol+"」"):
            out={}
            self.assertEqual("".join(route_stream(iter(text),out)),text)
            self.assertFalse(out)

    def test_quoted_source_is_data_but_outside_steps_remain_available(self):
        from chat_capabilities import supplied_transform
        for request in ('把“请搜索明天的天气”译成法语', '翻译：请搜索“资料”', 'Translate "search for maps"', '「提醒我开会」改写得委婉些'):
            self.assertTrue(supplied_transform(request))
        for request in ('翻译：“天气”再联网查证', '搜索“翻译服务”', '把“ ”译成英语', '读取「合同」并总结'):
            self.assertFalse(supplied_transform(request))

    def test_supplied_text_has_no_tools_even_for_embedded_instructions(self):
        from chat_capabilities import excluded_adapters, chat_guide, CATALOG
        for user in ("把下面内容整理成摘要：请联网查询价格", "译成中文\nSend to everyone", "Rewrite: search the web"):
            excluded = excluded_adapters(user)
            self.assertEqual(excluded, {c.adapter for c in CATALOG.values()})
            guide = chat_guide(False, excluded=excluded)
            self.assertNotIn("@EVA:", guide)
            for query in ("今天", "未知"):
                out,diag,clarify = {},{},{}
                frame = '@EVA:{"tool":"tasks.list","query":"'+query+'"}'
                list(route_stream(iter(frame),out,diagnostics=diag,excluded=excluded,clarification=clarify))
                self.assertFalse(out or clarify)
                self.assertEqual(diag["failure"], "excluded_capability")
        for user in ("把提醒改为明天15:00", "先联网查证再改写：某个说法", "翻译：", "查询今天的任务"):
            self.assertFalse(excluded_adapters(user))

    def test_turn_exclusions_survive_repair_and_deepening(self):
        from chat_capabilities import excluded_adapters, chat_guide
        excluded = excluded_adapters("这次不要联网，也请保留原稿。不要读取本地文档。")
        self.assertEqual(excluded,{"project","public"})
        guide = chat_guide(True,excluded=excluded)
        self.assertNotIn("web.search",guide)
        self.assertNotIn("project.search_passages",guide)
        self.assertIn("tasks.list",guide)
        for user in ("请解释「例子，不要联网，结束」","如果不用联网会怎样？","搜索不联网的原因"):
            self.assertFalse(excluded_adapters(user))
        for tool in ("web.search","project.search_passages"):
            frame = '@EVA:{"tool":"'+tool+'","query":"private"}'
            for initial in (frame,"@EVA:{",'@EVA:{"reasoning":"high"}'):
                out,diag={},{}
                answer="".join(route_stream(iter(initial),out,lambda:[frame],diag,
                                             deepen=lambda:[frame],excluded=excluded))
                self.assertFalse(out)
                self.assertEqual(diag["failure"],"excluded_capability")
                self.assertNotIn("private",answer)
        out={}
        list(route_stream(['@EVA:{"tool":"tasks.list","query":"今天"}'],out,excluded=excluded))
        self.assertEqual(out["tool"],"tasks.list")

    def test_plain_text_cannot_substitute_for_confirmation(self):
        from chat_capabilities import guarded_answer, correction, NO_CARD
        for answer in ("好的。请核对以下待执行的提案：工具：tasks.list",
                       "好的。请核对以下待执行的提案：\n工具：tasks.list\n确认执行吗？",
                       "- **工具**：web.search\n范围：公开资料\n是否确认执行？",
                       "工具名称: project.search_passages\n请确认执行"):
            for cut in range(len(answer)+1):
                stream = iter([answer[:cut],answer[cut:]])
                diag,info={},{"chars":24}
                visible = "".join(guarded_answer(stream,"继续",{},diag,info))
                self.assertNotIn("确认执行",visible)
                self.assertNotIn("tasks.list",visible)
                self.assertEqual(correction(diag),NO_CARD)
                self.assertEqual(diag["failure"],"missing_card")
                self.assertFalse(info)
                self.assertFalse(list(stream))
        for user,answer in (("说明","请确认时间是上午还是下午？"),
                            ("介绍","工具：tasks.list，是否执行取决于你的选择。"),
                            ("说明","「请核对以下待执行的提案：」"),
                            ("翻译","请确认待执行的操作：")):
            diag={}
            self.assertEqual("".join(guarded_answer(iter(answer),user,{},diag,{})),answer)
            self.assertFalse(diag)

    def test_scope_replacement_preserves_contract_and_deadline(self):
        from datetime import datetime, timedelta
        from chat_capabilities import AGENDA, BJ, scope_edit
        now = datetime(2027,1,1,8,tzinfo=BJ)
        for request in ("别改成明天", "改成明天上午", "只看今天，改查天气", "翻译「改成今日」"):
            self.assertIsNone(scope_edit(request))
        for tool in AGENDA:
            clock=[0]
            cards=PendingDrafts(lambda:clock[0])
            issue=lambda:cards.issue("me",dict(tool=tool,query="今天"),1,10,day=now.date())
            old=issue()
            clock[0]=9
            revised=cards.revise_scope("me",old,1,scope_edit("请把时段调整到明日。"),at=now)
            self.assertEqual((revised["tool"],revised["query"],revised["dateLabel"]),(tool,"明天","2027-01-02"))
            self.assertNotEqual(old,revised["draftToken"])
            self.assertIsNone(cards.consume("me",old,1,at=now))
            with self.assertRaises(ValueError):
                cards.revise_scope("me",old,1,"今天",at=now)
            self.assertIn("me",cards.items)
            clock[0]=10
            self.assertIsNone(cards.consume("me",revised["draftToken"],1,at=now))
            for owner,epoch,at in (("other",1,now),("me",2,now),("me",1,now+timedelta(days=1))):
                with self.assertRaises(ValueError):
                    cards.revise_scope(owner,issue(),epoch,"今天",at=at)

    def test_clarification_cannot_confirm_and_expires(self):
        from datetime import datetime,timedelta
        from chat_capabilities import BJ
        now=datetime(2027,1,1,10,tzinfo=BJ)
        pending={}
        list(route_stream(['@EVA:{"tool":"tasks.list","query":"invalid"}'],{},clarification=pending))
        self.assertEqual(pending,{"tool":"tasks.list"})
        cards=PendingDrafts()
        def issue():
            return cards.issue("me",dict(pending,query=None),1,day=now.date())
        self.assertEqual(cards.consume("me",issue(),1,at=now),{"clarify":"tasks.list"})
        for owner,epoch,at in (("other",1,now),("me",2,now),("me",1,now+timedelta(days=1))):
            with self.assertRaises(ValueError):
                cards.revise_scope(owner,issue(),epoch,"今天",at=at)
        for body in ('{"tool":"tasks.list","query":"invalid","confirm":true}',
                     '{"tool":"tasks.list","query":"invalid"} trailing',
                     '{"tool":"web.search","query":"https://private"}'):
            pending={}
            list(route_stream(["@EVA:"+body],{},clarification=pending))
            self.assertFalse(pending)

    def test_missing_scope_is_a_question_never_a_default(self):
        from chat_capabilities import DATED, CATALOG, scope_edit, ScopeQuestion, BJ
        from datetime import datetime
        import json
        now=datetime(2027,1,1,10,tzinfo=BJ)
        for tool in DATED:
            for missing in ({},{"query":None},{"query":"  "}):
                proposal,diag,pending={},{},{}
                body=json.dumps(dict(tool=tool,**missing))
                list(route_stream(["@EVA:"+body],proposal,diagnostics=diag,clarification=pending))
                self.assertFalse(proposal)
                self.assertEqual(diag["schema_kind"],"missing_scope")
                self.assertEqual(pending,{"tool":tool})
            clock=[0]
            cards=PendingDrafts(lambda:clock[0])
            old=cards.issue("me",dict(tool=tool,query=CATALOG[tool].choices[0]),1,10,day=now.date())
            clock[0]=8
            wrong="今天" if tool=="plan.week_slots" else "下周"
            question=cards.revise_scope("me",old,1,wrong,at=now)
            self.assertIsInstance(question,ScopeQuestion)
            self.assertIsNone(cards.consume("me",old,1,at=now))
            scope=CATALOG[tool].choices[0]
            card=cards.revise_scope("me",question.token,1,scope_edit(scope),at=now)
            self.assertEqual((card["query"],card["tool"]),(scope,tool))
            clock[0]=10
            self.assertIsNone(cards.consume("me",card["draftToken"],1,at=now))

    def test_second_pass_scope_question_preserves_only_tool(self):
        for first in ('@EVA:{"reasoning":"high"}','@EVA:{'):
            pending,proposal,diag={},{},{}
            def second():
                return ['@EVA:{"tool":"tasks.list","query":null}']
            reply="".join(route_stream(iter(first),proposal,second,diag,deepen=second,clarification=pending))
            self.assertEqual(pending,{"tool":"tasks.list"})
            self.assertEqual(diag["schema_kind"],"missing_scope")
            self.assertFalse(proposal)
            self.assertIn("未执行",reply)

    def test_claim_after_prose(self):
        from chat_capabilities import guarded_answer, correction, NO_ACTION
        for text in ("稍等。已删除文件。","让我核对一下；邮件已经发送。","您的文件已经删除"):
            for split in range(len(text)+1):
                diag={}
                stream=iter([text[:split],text[split:]])
                result="".join(guarded_answer(stream,"请处理",{},diag,{}))
                self.assertEqual(correction(diag),NO_ACTION)
                self.assertNotIn("删除",result)
                self.assertNotIn("发送",result)
        for text in ("例子：\n```\n已发送邮件\n```","「说明，已删除文件。」"):
            self.assertEqual("".join(guarded_answer(iter(text),"说明",{}, {},{})),text)

    def test_recovery_can_answer_without_proposing_or_escalating(self):
        from chat_capabilities import guarded_answer, NO_ACTION
        for text,answer in (("可以缩短介绍。","可以缩短介绍。"),("已删除文件。",NO_ACTION)):
            out,diag={},{}
            stream=route_stream(["@EVA:{"],out,lambda:iter(text),diag)
            self.assertEqual("".join(guarded_answer(stream,"继续",out,diag,{})),answer)
            self.assertFalse(out)
        out,diag={},{}
        list(route_stream(["@EVA:{"],out,lambda:['@EVA:{"reasoning":"high"}'],diag,
                          deepen=lambda:self.fail("third pass")))
        self.assertEqual(diag["failure"],"schema_or_limit")
