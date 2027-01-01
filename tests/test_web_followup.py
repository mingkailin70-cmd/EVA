from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlsplit,parse_qs
import public_web as web
from research_desk import ResearchDesk

A="https://docs.python.org/a"
B="https://developer.mozilla.org/b"

class FollowupTests(TestCase):
    def setUp(self):
        self.route=1;self.calls=[];self.d=ResearchDesk()
        self.enterContext(patch.object(web,"network",lambda:self.route))
        self.enterContext(patch.object(web,"fetch",side_effect=self.fetch))
    def fetch(self,url,route,guard,events):
        guard();self.calls.append(url)
        if 'bing.com/search' in url:
            q=parse_qs(urlsplit(url).query)['q'][0]
            hits=[A] if q=="first guide" else [A,B] if q=="second guide" else []
            html="<title>Fixture</title>"+''.join(f'<h2><a href="{u}">Python fixture</a></h2>' for u in hits)
        else:html=f"<title>Fixture</title><p>Python public guide matching this source reference at {url}.</p>"
        events.append(web.provenance.event(url,html.encode(),"TLSv1.3",b"fixture",1));return html
    def call(self,key,action,**fields):
        return self.d.request("owner",dict(id=key,action=action,**fields))
    def start(self,q="first guide"):
        key=self.d.request("owner",dict(action="prepare",query=q))["id"]
        return key,self.call(key,"search",query=q)
    def test_followup_preserves_first_and_binding(self):
        key,r=self.start();first=r["hits"][0]
        p=self.call(key,"followup_prepare",query="second guide")
        self.assertEqual(len(self.calls),1)
        with self.assertRaises(PermissionError):
            self.d.request("other",dict(id=key,action="followup",nonce=p["nonce"]))
        r=self.call(key,"followup",nonce=p["nonce"])
        self.assertEqual(len(self.calls),2)
        self.assertEqual(r["queries"],["first guide","second guide"])
        self.assertEqual(len(r["hits"]),2)
        self.assertEqual(r["hits"][0]["id"],first["id"])
        self.assertEqual(r["hits"][0]["seen_queries"],r["queries"])
        self.assertEqual(r["hits"][1]["query"],"second guide")
        self.assertEqual(r["sources"],[])
        self.assertNotEqual(r["search_receipts"]["first guide"]["digest"],r["search_receipts"]["second guide"]["digest"])
        with self.assertRaises(PermissionError):self.call(key,"followup",nonce=p["nonce"])
        selection=self.call(key,"select",ids=[h["id"] for h in r["hits"]],term="Python")
        result=self.call(key,"read",nonce=selection["nonce"])
        self.assertEqual([p["evidence"]["query"] for p in result["pages"]],["first guide","second guide"])
        self.assertEqual(result["sources"],[])
    def test_cancel_and_route(self):
        key,_=self.start();p=self.call(key,"followup_prepare",query="second guide")
        self.call(key,"cancel")
        with self.assertRaises(PermissionError):self.call(key,"followup",nonce=p["nonce"])
        self.assertEqual(len(self.calls),1)
        key,_=self.start();p=self.call(key,"followup_prepare",query="second guide")
        self.route=2
        with self.assertRaises(OSError):self.call(key,"followup",nonce=p["nonce"])
        self.assertEqual(len(self.calls),2)
    def test_baidu_preview_superseded_by_followup(self):
        key,r=self.start("empty first");old=r["fallback"]["nonce"]
        p=self.call(key,"followup_prepare",query="empty second");r=self.call(key,"followup",nonce=p["nonce"])
        self.assertEqual(r["fallback"]["query"],"empty second")
        self.assertNotEqual(r["fallback"]["nonce"],old)
        self.assertEqual(len(self.calls),2)
        with self.assertRaises(PermissionError):self.call(key,"baidu",nonce=old)
        self.assertEqual(len(self.calls),2)

    def test_visual_only_second_round_is_not_source_or_draft(self):
        key,_=self.start()
        proposal=self.call(key,"followup_prepare",query="second guide")
        hits=self.call(key,"followup",nonce=proposal["nonce"])["hits"]
        selected=self.call(key,"select",ids=[hits[1]["id"]],term="diagram",visual=True)
        ocr=dict(lines=[dict(text="diagram",box=[1,2,3,4])],width=800,height=540)
        with patch("background_view.screenshot",return_value=b"pixels") as screen,patch("image_ocr.capture",return_value=ocr):
            result=self.call(key,"read",nonce=selected["nonce"])
        page=result["pages"][0]
        self.assertIn(B,screen.call_args.args[0])
        self.assertEqual(page["evidence"]["query"],"second guide")
        self.assertEqual(page["visual"]["state"],"visual_observed")
        self.assertEqual(len(self.calls),3)
        self.assertFalse(result.get("draft"))
        self.assertEqual(result["sources"],[])

    def test_no_origin_excerpt_recovery_uses_existing_confirmation(self):
        # 合成正文不匹配，模拟原站传输；真实接口验证证据、授权和第二轮。
        import origin_reader
        from source_receipt import event
        key, discovered = self.start()
        url = discovered["hits"][0]["url"]
        reads = []

        def unrelated(u, route, guard):
            guard()
            reads.append(u)
            body = "<html><head><title>General guide</title></head><body><p>A broad public overview with no specific requested material.</p></body></html>"
            receipt = event(u, body.encode(), "TLSv1.3", b"fixture", 1, "article")
            receipt.update(trust="origin_tls", peer="8.8.8.8", addresses=["8.8.8.8"],
                           resolver="dns.google", redirects=0)
            return body, receipt

        task = self.d.compare_start("owner", "Python")["id"]
        with patch.object(origin_reader, "read", side_effect=unrelated):
            pending = self.call(task, "compare_prepare", url=url)
            self.assertEqual(reads, [])
            result = self.call(pending["id"], "direct_read", nonce=pending["nonce"])
            self.assertEqual(result["sources"], [])
            review = self.call(task, "compare_review")
            self.assertEqual(reads, [url])
            self.assertEqual(len(self.calls), 1)
        self.assertEqual(review["matching_origin_publisher_count"], 0)
        self.assertFalse(review["claim_proven"])
        self.assertNotIn("review", review)
        hint = review["recovery"]
        self.assertEqual(hint["state"], "no_matching_origin_excerpt")
        self.assertFalse(hint["report_ready"])
        self.assertEqual(hint["action"], "prepare")
        self.assertTrue(hint["query_requires_user_review"])
        self.assertTrue(hint["search_requires_confirmation"])
        self.assertEqual(hint["existing_discovery_option"], "followup_prepare_if_available")
        self.assertNotIn("nonce", hint)
        self.assertNotIn("query", hint)
        # 明确的新检索词使用原second-pass票据，预览和撤销都不额外发送。
        proposal = self.call(key, "followup_prepare", query="second guide")
        self.assertEqual(len(self.calls), 1)
        self.call(key, "cancel")
        with self.assertRaises(PermissionError):
            self.call(key, "followup", nonce=proposal["nonce"])
        self.assertEqual(len(self.calls), 1)
        # 原任务撤销后提示不附带执行权；另起普通原搜索仍须确认。
        self.call(task, "compare_cancel")
        with self.assertRaises(PermissionError):
            self.call(task, "compare_review")
        fresh = self.d.request("owner", dict(action=hint["action"], query="second guide"))
        self.assertEqual(len(self.calls), 1)
        final = self.call(fresh["id"], "search", query=fresh["query"])
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(final["sources"], [])
        self.assertEqual(final["queries"], ["second guide"])
        self.assertEqual(len(final["hits"]), 2)
        self.assertEqual(reads, [url])

    def test_title_cues_distinguish_eligibility_and_latest_query_observation(self):
        first=A
        exact=B
        unsafe="https://example.com/limit"
        def fetch(url,route,guard,events):
            guard();self.calls.append(url)
            q=parse_qs(urlsplit(url).query)['q'][0]
            rows=([(first,"HTTP overview"),(exact,"Web guide"),(unsafe,"429 Retry-After")]
                  if q=="HTTP 429" else
                  [(first,"HTTP overview"),(exact,"429 Retry-After HTTP"),(unsafe,"429 Retry-After")])
            html="".join(f'<h2><a href="{u}">{title}</a></h2>' for u,title in rows)
            events.append(web.provenance.event(url,html.encode(),"TLSv1.3",b"fixture",1))
            return html
        with patch.object(web,"fetch",side_effect=fetch):
            key,r=self.start("HTTP 429")
            self.assertEqual(len(self.calls),1)
            old={h["url"]:h for h in r["hits"]}
            self.assertTrue(old[first]["eligible"])
            self.assertFalse(old[unsafe]["eligible"])
            self.assertEqual(r["title_match_hint"]["candidate_ids"],[old[first]["id"]])
            p=self.call(key,"followup_prepare",query="429 Retry-After")
            self.assertEqual(len(self.calls),1)
            r=self.call(key,"followup",nonce=p["nonce"])
        self.assertEqual(len(self.calls),2)
        now={h["url"]:h for h in r["hits"]}
        self.assertEqual(now[exact]["title"],"Web guide")
        self.assertEqual(now[exact]["title_overlap"][1]["title"],"429 Retry-After HTTP")
        self.assertEqual(now[exact]["id"],old[exact]["id"])
        self.assertEqual(now[exact]["search_sha256"],old[exact]["search_sha256"])
        self.assertEqual(r["title_match_hint"]["candidate_ids"],[old[exact]["id"]])
        self.assertFalse(r["title_match_hint"]["verified_relevance"])
        self.assertEqual(r["sources"],[])
        self.assertNotIn("429",ResearchDesk._title_terms("1429"))
        self.assertIn("检索",ResearchDesk._title_terms("公开检索结果"))
        self.assertEqual(ResearchDesk._title_terms("ＡＢＣ检索"),{"abc","检索"})

    def test_second_round_stagnation_has_optional_confirmed_fallback(self):
        def fetch(url,route,guard,events):
            guard();self.calls.append(url)
            if "bing.com" in url:
                html=f'<h2><a href="{A}">Public file reference</a></h2>'
            else:
                self.assertIn("baidu.com",url)
                html=f'<title>Public Search</title><h2><a href="{B}">Public guide</a></h2>'
            events.append(web.provenance.event(url,html.encode(),"TLSv1.3",b"fixture",1))
            return html
        with patch.object(web,"fetch",side_effect=fetch):
            key,first=self.start("file format")
            self.assertNotIn("fallback",first)
            self.assertEqual(first["discovery_progress"]["new_urls"],1)
            proposed=self.call(key,"followup_prepare",query="file format site:docs.python.org")
            self.assertEqual(len(self.calls),1)
            second=self.call(key,"followup",nonce=proposed["nonce"])
            self.assertEqual(len(self.calls),2)
            self.assertEqual(second["hits"][0]["title_overlap"][-1]["query_terms"],2)
            self.assertEqual(second["hits"][0]["title_overlap"][-1]["matched_terms"],1)
            self.assertEqual(second["discovery_progress"]["state"],"no_new_candidate_urls")
            self.assertEqual(second["discovery_progress"]["new_urls"],0)
            self.assertEqual(second["discovery_progress"]["repeated_urls"],1)
            self.assertFalse(second["discovery_progress"]["independent_sources_verified"])
            self.assertEqual(second["fallback"]["reason"],"no_new_candidate_urls")
            self.assertEqual(second["sources"],[])
            self.assertTrue(second["hits"][0]["eligible"])
            self.assertEqual(self.d.jobs[key]["state"],"select")
            nonce=second["fallback"]["nonce"]
            with self.assertRaises(PermissionError):
                self.d.request("other",dict(id=key,action="baidu",nonce=nonce))
            with self.assertRaises(PermissionError):
                self.call(key,"baidu",nonce="bogus")
            self.assertEqual(len(self.calls),2)
            discovered=self.call(key,"baidu",nonce=nonce)
            self.assertEqual(len(self.calls),3)
            self.assertTrue(discovered["discovery_only"])
            self.assertEqual(discovered["sources"],[])
            self.assertFalse(discovered["hits"][0]["eligible"])
            with self.assertRaises(PermissionError):
                self.call(key,"baidu",nonce=nonce)
            self.assertEqual(len(self.calls),3)
        self.assertEqual(ResearchDesk._query_title_terms("file format SITE:docs.python.org"),{"file","format"})
        self.assertIn("site",ResearchDesk._query_title_terms('file "site:docs.python.org"'))
        self.assertIn("site",ResearchDesk._query_title_terms("site:concept"))

    def test_baidu_redirect_preserves_existing_selection_without_retry(self):
        def fetch(url,route,guard,events):
            from urllib.parse import urlsplit
            guard()
            self.calls.append(url)
            if urlsplit(url).hostname=="www.baidu.com":
                raise web.BaiduSearchStopped("redirect")
            html=f'<h2><a href="{A}">Public file reference</a></h2>'
            events.append(web.provenance.event(url,html.encode(),"TLSv1.3",b"fixture",1))
            return html
        with patch.object(web,"fetch",side_effect=fetch):
            key,_=self.start("file format")
            p=self.call(key,"followup_prepare",query="file format site:docs.python.org")
            second=self.call(key,"followup",nonce=p["nonce"])
            nonce=second["fallback"]["nonce"]
            stopped=self.call(key,"baidu",nonce=nonce)
            self.assertEqual(stopped["fallback_stopped"],{"engine":"百度","reason":"redirect","retry_allowed":False})
            self.assertEqual(stopped["hits"],second["hits"])
            self.assertEqual(stopped["search_receipts"],second["search_receipts"])
            self.assertEqual(stopped["sources"],[])
            self.assertNotIn("fallback",stopped)
            with self.assertRaises(PermissionError):
                self.call(key,"baidu",nonce=nonce)
            self.assertEqual(len(self.calls),3)
            selection=self.call(key,"select",ids=[stopped["hits"][0]["id"]],term="file")
            self.assertEqual(selection["urls"],[A])
            self.assertEqual(len(self.calls),3)
