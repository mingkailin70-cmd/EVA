"""Offline smoke check for the actual isolated v1.2 Agent entry."""
import json,unittest,sys
from dataclasses import replace
from agent_loop import AgentLoop
from p3_web import Hit, Receipt
from evidence import BrowserPage

QUERY="How should I air-dry a wool sweater?"
BODY="For this fixture, dry the sweater flat on a clean towel, away from direct heat."
URL="https://www.iana.org/domains/reserved"

def forbidden(*a, **kw):
    raise AssertionError("unexpected model/database call")

class Fixture:
    def __init__(self):
        self.log=[];self.override={}
    def search(self,q,**kw):
        self.log.append(("search",q))
        return [Hit("Offline garment care example",URL),Hit("local", "https://127.0.0.1/x")]
    def read(self,url,*,query,request_id,deadline):
        self.log.append(("read",url))
        page=BrowserPage(query,"Offline garment care example",url,"Fixture page","", "body_verified", BODY)
        return replace(Receipt(request_id,url,page,True,True,True),**self.override)

def call(provider=None, confirmation=QUERY):
    return AgentLoop(forbidden,forbidden).run_web_research(
        "fixture", "local-test-1234",QUERY,confirmation,provider=provider)[0]

class Checks(unittest.TestCase):
    def test_discovery_read_cite(self):
        f=Fixture(); r=call(f)
        self.assertEqual(r["state"],"single_source_reference")
        data=r["observations"][0]["data"]
        self.assertEqual(data["sources"][0]["passage"],BODY)
        self.assertEqual(len(data["results"]),1)
        self.assertEqual(set(data["stage_ms"]),{"search","body","citation"})
        self.assertEqual(r["writes"],0)
        self.assertEqual(f.log,[("search",QUERY),("read",URL)])
    def test_confirmation_blocks_all_calls(self):
        f=Fixture();self.assertEqual(call(f,"wrong")["state"],"confirmation_required")
        self.assertEqual(f.log,[])
    def test_no_provider(self):
        self.assertEqual(call()["state"],"unavailable")
    def test_unverified_connection_never_cites(self):
        for k in ("destination_verified","tls_verified","redirects_verified"):
            f=Fixture();f.override[k]=False
            r=call(f)
            self.assertEqual(r["state"],"discovery_only")
            self.assertEqual(r["observations"][0]["data"]["sources"],[])
    def test_stale_request_binding(self):
        f=Fixture();f.override["request_id"]="old"
        self.assertEqual(call(f)["state"],"discovery_only")
    def test_wrong_click_binding(self):
        f=Fixture();f.override["clicked_url"]="https://other.org/article"
        self.assertEqual(call(f)["state"],"discovery_only")
    def test_blocked_final_url(self):
        f=Fixture();f.override["page"]=BrowserPage(QUERY,"result","https://127.0.0.1/index","Local","", "body_verified",BODY)
        self.assertEqual(call(f)["state"],"discovery_only")

if __name__=="__main__":
    if "--demo" in sys.argv:
        print(json.dumps({"mode":"offline_fixture","result":call(Fixture())},ensure_ascii=False))
    else:
        unittest.main()