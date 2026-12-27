from unittest import TestCase
from unittest.mock import patch
import public_web as web
from research_desk import ResearchDesk
URL="https://docs.python.org/3/library/os.html"
HTML="<html><head><title>Fixture</title></head><body><p>The alternate keyword is explicitly present in the same authorized document.</p></body></html>"
class CacheRetry(TestCase):
 def setUp(self):
    self.calls=[];self.d=ResearchDesk();self.route=1
    self.enterContext(patch.object(web,"network",lambda:self.route))
    self.enterContext(patch.object(web,"fetch",side_effect=self.fetch))
 def fetch(self,url,route,guard,events):
    guard();self.calls.append(url)
    html=f'<h2><a href="{URL}">Public guide</a></h2>' if "bing.com" in url else HTML
    events.append(web.provenance.event(url,html.encode(),"TLSv1.3",b"fixture",1))
    return html
 def call(self,key,action,**fields):
    return self.d.request("owner",dict(id=key,action=action,**fields))
 def start(self,opt=True,term="missing"):
    key=self.d.request("owner",dict(action="prepare",query="public fixture"))["id"]
    r=self.call(key,"search",query="public fixture")
    p=self.call(key,"select",ids=[r["hits"][0]["id"]],term=term,cache_retry=opt)
    scope=self.d.jobs[key]["scope"];end=self.d.jobs[key]["until"]
    result=self.call(key,"read",nonce=p["nonce"])
    return key,result,scope,end
 def test_once_cache_no_network(self):
    k,r,scope,end=self.start()
    self.assertFalse(r["pages"][0]["passages"]);self.assertEqual(end,self.d.jobs[k]["until"])
    with self.assertRaises(PermissionError):self.d.request("other",dict(id=k,action="cache_retry",nonce=r["cache_retry"]["nonce"],term="alternate"))
    result=self.call(k,"cache_retry",nonce=r["cache_retry"]["nonce"],term="alternate")
    self.assertEqual(len(self.calls),2);self.assertEqual(len(result["passages"]),1)
    self.assertEqual(result["body_sha256"],r["pages"][0]["evidence"]["body_sha256"])
    self.assertEqual(result["sources"],[]);self.assertEqual(result["old_term"],"missing")
    self.assertEqual(result["old_passages_count"],0);self.assertTrue(scope.stop.is_set())
    self.assertNotIn(k,self.d.jobs)
    with self.assertRaises(PermissionError):self.call(k,"cache_retry",nonce=r["cache_retry"]["nonce"],term="other")
 def test_opt_in_and_success_no_cache(self):
    for opt,term in [(False,"missing"),(True,"alternate")]:
       k,r,scope,_=self.start(opt,term)
       self.assertNotIn("cache_retry",r);self.assertTrue(scope.stop.is_set())
       self.assertNotIn("scope",self.d.jobs.get(k,{}))
 def test_cancel_route_expiration_and_second_miss(self):
    for mode in ("cancel","route","expiry","second_miss"):
       k,r,scope,_=self.start();before=len(self.calls)
       if mode=="cancel":self.call(k,"cancel")
       elif mode=="route":self.route+=1
       elif mode=="expiry":self.d.jobs[k]["retry_timer"].cancel();self.d._expire_retry(k,self.d.jobs[k])
       if mode=="second_miss":
          x=self.call(k,"cache_retry",nonce=r["cache_retry"]["nonce"],term="absent")
          self.assertFalse(x["passages"])
       else:
          with self.assertRaises((PermissionError,OSError)):self.call(k,"cache_retry",nonce=r["cache_retry"]["nonce"],term="alternate")
       self.assertTrue(scope.stop.is_set());self.assertNotIn(k,self.d.jobs);self.assertEqual(len(self.calls),before)
