"""真实 Edge、合成原站TLS证据、隔离HTTP；不发公网。"""
from pathlib import Path
import os,sys,tempfile,threading,time
from playwright.sync_api import sync_playwright,expect
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
with tempfile.TemporaryDirectory(dir=root) as tmp, tempfile.TemporaryDirectory(prefix="eva-report-output-") as output:
    base=Path(tmp)
    os.environ.update(EVA_DB=str(base/'main.db'),EVA_PROJECT_DB=str(base/'registry.db'),EVA_NO_MODEL='1',EVA_ENGINE_ASSETS=str(root))
    import server as s,public_web as web,origin_reader
    s.initialize()
    import json
    class Model:
        def complete_idle(self,queue,request):
            assert not request.history and len(json.loads(request.user)["groups"])==2
            return json.dumps([["支持","A1"],["不足",None]])
    s.model_port=Model
    calls=[]
    route=[1]
    web.network=lambda:route[0]
    def read(url,network,guard):
        guard();calls.append(url);assert network==route[0]
        passage="public documentation describes export." if url.endswith("/a") else "examples explain how to read a file."
        html=f'<head><base href="https://example.org/data/"></head><a href="report#part">source</a><title>Fixture</title><p>Python matching {passage}</p>'
        # 两页都提到 ECMA 404，RFC 8259 在第一页只出现在脚本中。
        html += "<p>ECMA 404</p>" + ("<script>/* RFC 8259 */</script>" if url.endswith("/a") else "<p>RFC 8259</p>")
        e=web.provenance.event(url,html.encode(),'TLSv1.3',b'cert',1,'article')
        peer='127.0.0.1' if url.endswith('/bad') else '8.8.8.8'
        e.update(trust='origin_tls',peer=peer,addresses=[peer],resolver='dns.google',redirects=0)
        guard();return html,e
    origin_reader.read=read
    def denied(*a):raise AssertionError("unexpected network")
    web.fetch=denied
    http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler);s.PORT=http.server_port
    threading.Thread(target=http.serve_forever,daemon=True).start()
    origin='http://127.0.0.1:'+str(s.PORT)
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(channel='msedge',chromium_sandbox=True)
            context=browser.new_context();page=context.new_page();page.set_default_timeout(5000)
            errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
            page.goto(origin+'/agent')
            page.locator('#direct-url').locator('xpath=ancestor::details').evaluate('(e)=>e.open=true')
            state=page.locator('#compare-state')
            def click(selector):
                with page.expect_response('**/api/agent/research-desk') as response:
                    page.click(selector)
                return response.value
            def replay(payload):
                return page.request.post(origin+'/api/agent/research-desk',data=payload,headers={'Origin':origin})
            def start(term='Python'):
                page.fill('#direct-term',term)
                r=click('#compare-start')
                assert r.ok
                expect(state).to_contain_text('比较任务已建立')
                return r.json()['id'],r.request.post_data_json['session']
            def prepare(url):
                before=len(calls)
                page.fill('#direct-url',url)
                r=click('#direct-next')
                assert r.ok and r.json()['verify'] is True and len(calls)==before
                expect(page.locator('#direct-state')).to_contain_text(url)
                return r
            def readurl(url, expected='Python matching'):
                before=len(calls);prepare(url)
                r=click('#direct-next')
                assert r.ok and len(calls)==before+1 and calls[-1]==url
                expect(page.locator('#direct-output')).to_contain_text(expected)
                return r
            a='https://docs.python.org/a'
            b='https://developer.mozilla.org/b'
            key,session=start()
            assert calls==[]
            r1=readurl(a)
            assert replay(r1.request.post_data_json).status==409
            r=click('#compare-review');assert r.ok
            assert r.json()['candidate_pairs']==[]
            expect(state).to_contain_text('候选来源对 0')
            assert replay(dict(session=session,action='compare_prepare',id=key,url=a)).status==409
            assert replay(dict(session='other',action='compare_review',id=key)).status==409
            assert replay(dict(session=session,action='compare_review',id=key,records=[])).status==422
            readurl(b)
            r=click('#compare-review');assert r.ok
            data=r.json();assert data['candidate_pairs']==[[a,b]] and not data['claim_proven'] and not data['publisher_independence_verified']
            assert data["origin_checks"][0]["shared_link_count"] == 1
            assert data["origin_checks"][0]["common_standards"] == ["ECMA 404"]
            expect(state).to_contain_text('候选来源对 1')
            expect(page.locator('#compare-output')).to_contain_text('SHA-256')
            expect(page.locator('#compare-output blockquote')).to_have_count(2)
            expect(page.locator('#compare-output blockquote').first).to_contain_text('Python matching')
            assert len(calls)==2
            preview = dict(session=session, action="report_preview", id=key)
            s.REPORT_OUTPUT = None
            assert replay(preview).status == 409
            s.REPORT_OUTPUT = s.project_report.TempOutput(output)
            draft = replay(preview).json()
            assert draft["writes"] == 0 and not list(Path(output).iterdir())
            decide = dict(session=session, action="report_decide", id=key, nonce=draft["nonce"], confirmed=True)
            assert replay(dict(decide, session="other")).status == 409
            assert replay(dict(decide, confirmed=False)).json()["state"] == "cancelled"
            assert replay(decide).status == 409 and not list(Path(output).iterdir())
            decide["nonce"] = replay(preview).json()["nonce"]
            saved = replay(decide).json()
            import hashlib
            doc = Path(saved["path"])
            assert doc.parent == Path(output) and hashlib.sha256(doc.read_bytes()).hexdigest() == saved["sha256"]
            assert replay(decide).status == 409 and len(list(Path(output).iterdir())) == 1
            assert len(calls) == 2
            print("Isolated HTTP: cancelled/replayed/cross-session refused; DOCX verified once")
            if "--leave-review" in sys.argv:
                pending = prepare("https://www.w3.org/new").json()
                page.goto("about:blank")
                deadline = time.monotonic()+3
                while key in s.research_desk.compares and time.monotonic()<deadline:
                    time.sleep(.05)
                assert key not in s.research_desk.compares, "comparison still active"
                assert replay(dict(session=session,action="compare_review",id=key)).status==409
                assert replay(dict(session=session,action="direct_read",id=pending["id"],nonce=pending["nonce"])).status==409
                assert len(calls)==2 and not errors
                print("PASS",browser.version,"comparison and pending page released, 2 synthetic reads")
                browser.close()
                sys.exit(0)
            page.locator('#compare-output input').fill('Python matching public documentation')
            r=click('#compare-output button')
            assert r.ok and r.json()['verdict']=='insufficient' and not r.json()['claim_proven']
            expect(page.locator('#compare-output')).to_contain_text('摘录不足')
            assert replay(r.request.post_data_json).status==409 and len(calls)==2
            print('Local synthetic model: insufficient, no new network, replay 409')
            # 摘要生成后另一线程发起新预览，即使随即取消也不能签旧票。
            import research_desk
            from unittest.mock import patch
            original=research_desk.summarize
            def during_review(*args):
                summary=original(*args)
                def interrupt():
                    desk=s.research_desk
                    ticket=desk.compare_prepare(session,key,'https://www.w3.org/new')
                    desk.request(session,dict(action='cancel',id=ticket['id']))
                worker=threading.Thread(target=interrupt)
                worker.start()
                worker.join(timeout=2)
                assert not worker.is_alive()
                return summary
            with patch.object(research_desk,'summarize',during_review):
                stale=replay(dict(session=session,action='compare_review',id=key))
                assert stale.status==409 and 'review' not in stale.json()
            assert s.research_desk.compares[key]["pending"] is None
            print('Concurrent prepare/cancel invalidated summary: HTTP 409')
            # Compare cancel clears pending ticket, no request.
            r=prepare('https://www.w3.org/new')
            pending=r.json()
            page.click('#compare-stop')
            expect(state).to_contain_text('清空')
            assert replay(dict(session=session,action='direct_read',id=pending['id'],nonce=pending['nonce'])).status==409
            assert replay(dict(session=session,action='compare_review',id=key)).status==409
            assert len(calls)==2
            # Invalid TLS peer stops atomically; no stored record.
            key,session=start()
            prepare('https://docs.python.org/bad')
            r=click('#direct-next')
            assert r.status==422 and len(calls)==3
            expect(state).to_contain_text('重新')
            assert replay(dict(session=session,action='compare_review',id=key)).status==409
            # Changed route before review purges observed records and UI.
            key,session=start();readurl(a)
            route[0]=2
            r=click('#compare-review')
            assert r.status==409 and len(calls)==4
            expect(state).to_contain_text('失效')
            assert not s.research_desk.compares.get(key)
            # Expiry purges compare records on next request; no new network.
            key,session=start();readurl(a)
            with s.research_desk.lock:
                s.research_desk.compares[key]["until"]=time.monotonic()-1
            r=click('#compare-review');assert r.status==409 and len(calls)==5
            assert not s.research_desk.compares.get(key)
            key,session=start('Unrelatedtopic')
            readurl(a, '没有匹配段落')
            r=click('#compare-review')
            assert r.ok and r.json()['recovery']['report_ready'] is False
            page.fill('#terms','existing')
            page.get_by_role('button',name='修改搜索关键词').click()
            expect(page.locator('#terms')).to_be_focused()
            expect(page.locator('#terms')).to_have_value('existing')
            assert len(calls)==6
            page.click('#compare-stop')
            expect(state).to_contain_text('清空')
            # Actual second Edge tab changes local session signal; original clears/cancels.
            key,session=start();readurl(a)
            page2=page.context.new_page();page2.goto(origin+'/agent')
            page2.evaluate("localStorage.setItem('eva.activeSession','compare-fixture-other')")
            expect(state).to_contain_text('会话已切换')
            assert replay(dict(session=session,action='compare_review',id=key)).status==409
            assert len(calls)==7
            page2.close()
            assert not errors
            print('Edge: comparison create/preview 0 network; each confirm 1 synthetic origin; single no pair, two distinct candidate pair, no independence/claim; duplicate/cross-owner/replay/cancel/route/expiry/session 409, client records and invalid TLS 422, pending canceled, JS errors 0')
            browser.close()
    finally:http.shutdown();http.server_close()
