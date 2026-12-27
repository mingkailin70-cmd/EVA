from unittest import TestCase
from unittest.mock import patch
from dataclasses import replace
from ports.web.unknown_native import NativeUnknownPicker
import public_web as web
import origin_reader
from source_receipt import event

class NativeUnknownTests(TestCase):
    def setUp(self):
        self.p=NativeUnknownPicker()
        self.route=1
        self.enterContext(patch.object(web,"network",lambda:self.route))
        self.key=self.p.request("owner",{"action":"offer"})["id"]
    def read(self,url,route,guard,explicit_host=None):
        guard()
        text="<title>Fixture</title><p>Python public fixture matching text.</p>"
        r=event(url,text.encode(),"TLSv1.3",b"cert",1,"article")
        r.update(trust="origin_tls",redirects=0,peer="8.8.8.8")
        return text,r
    def choose(self):return self.p.choose_local(self.key,"https://www.example.org/a","Python")
    def test_local_only_and_exact(self):
        with patch.object(origin_reader,"_read",side_effect=self.read) as read:
            for data in (dict(action="offer",url="https://evil.org"),dict(action="confirm",id=self.key),
                         dict(action="status",id=self.key,nonce="x"),dict(action="status",id=self.key,records=[])):
                with self.assertRaises(ValueError):self.p.request("owner",data)
            with self.assertRaises(PermissionError):self.p.request("other",dict(action="status",id=self.key))
            proposal=self.choose()
            read.assert_not_called()
            with self.assertRaises(PermissionError):self.p.confirm_local(self.key,replace(proposal))
            result=self.p.confirm_local(self.key,proposal)
            self.assertEqual(result["sources"],[])
            self.assertEqual(self.p.request("owner",dict(action="status",id=self.key))["state"],"observed")
            with self.assertRaises(PermissionError):self.p.confirm_local(self.key,proposal)
            read.assert_called_once()
    def test_cancel_or_lease_or_route(self):
        with patch.object(origin_reader,"_read") as read:
            p=self.choose();self.p.request("owner",dict(action="cancel",id=self.key))
            with self.assertRaises(PermissionError):self.p.confirm_local(self.key,p)
            self.key=self.p.request("owner",{"action":"offer"})["id"];p=self.choose()
            self.p.jobs[self.key]["lease"]=0
            with self.assertRaises(PermissionError):self.p.confirm_local(self.key,p)
            self.key=self.p.request("owner",{"action":"offer"})["id"];p=self.choose()
            self.route=2
            with self.assertRaises(PermissionError):self.p.confirm_local(self.key,p)
            read.assert_not_called()
    def test_cancel_during_read(self):
        p=self.choose()
        def cancelled(*args,**kw):
            r=self.read(*args,**kw)
            self.p.request("owner",dict(action="cancel",id=self.key))
            return r
        with patch.object(origin_reader,"_read",side_effect=cancelled):
            with self.assertRaises(PermissionError):self.p.confirm_local(self.key,p)
        self.assertNotIn(self.key,self.p.jobs)
