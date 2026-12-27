import unittest
from unittest.mock import patch
import origin_reader,public_web as web
from ports.web.unknown_native import NativeUnknownPicker
from source_receipt import event

URL="https://www.example.org/guide"
NEXT="https://www.example.org/another"
HTML="""<title>Guide</title><p>Python unknown fixture documentation.</p>
<a href="/another">next</a><a href="https://other.org/x">foreign</a>
<a href="/guide?secret=x">query</a><a href="/go/x">redirect</a>
<a href="/login">login</a><a href="/other" download>download</a>
<a href="javascript:alert(1)">script</a>"""

class UnknownNavigationTests(unittest.TestCase):
 def setUp(self):
  self.p=NativeUnknownPicker();self.calls=[];self.route=1;self.html=HTML;self.mismatch=False
  self.enterContext(patch.object(web,"network",lambda:self.route))
  self.enterContext(patch.object(origin_reader,"_read",self.read))
 def read(self,url,route,guard,*,explicit_host):
  guard();self.calls.append(url)
  r=event(url,(self.html+("x" if self.mismatch else "")).encode(),"TLSv1.3",b"fixture",1,"article")
  r.update(trust="origin_tls",redirects=0)
  return self.html,r
 def offer(self):
  return self.p.request("owner",{"action":"offer"})["id"]
 def observe(self):
  k=self.offer();p=self.p.choose_local(k,URL,"Python")
  return k,self.p.confirm_local(k,p)
 def follow(self,k,index=0,owner="owner"):
  return self.p.request(owner,dict(action="offer_navigation",id=k,index=index))["id"]
 def test_followup_is_new_exact_once(self):
  k,r=self.observe()
  self.assertEqual(r["navigation"],[NEXT])
  self.assertEqual(r["sources"],[])
  for i in (True,-1,1):
   with self.assertRaises((ValueError,PermissionError)):self.follow(k,i)
  with self.assertRaises(PermissionError):self.follow(k,owner="other")
  n=self.follow(k)
  self.assertNotEqual(k,n);self.assertEqual(self.p.selected_url(n),NEXT)
  with self.assertRaises(PermissionError):self.follow(k)
  with self.assertRaises(PermissionError):self.p.choose_local(n,URL,"Python")
  p=self.p.choose_local(n,NEXT,"Python")
  self.assertEqual(self.calls,[URL])
  self.p.request("owner",dict(action="cancel",id=n))
  with self.assertRaises(PermissionError):self.p.confirm_local(n,p)
  self.assertEqual(self.calls,[URL])
  k,r=self.observe();n=self.follow(k);p=self.p.choose_local(n,NEXT,"Python")
  self.p.confirm_local(n,p)
  self.assertEqual(self.calls,[URL,URL,NEXT])
 def test_challenge_error_hash_and_network(self):
  for html in (HTML.replace("Guide","404 Not Found"),HTML.replace("Guide","Login"),HTML+'<base href="/x/">',HTML+'<meta http-equiv="refresh" content="0;url=/next">'):
   self.html=html
   k,r=self.observe();self.assertEqual(r["navigation"],[])
   self.p.discard_local(k)
  self.html=HTML+'<input type="password">'
  k=self.offer();p=self.p.choose_local(k,URL,"Python")
  with self.assertRaises(OSError):self.p.confirm_local(k,p)
  self.p.discard_local(k)
  self.html=HTML;self.mismatch=True
  k,r=self.observe();self.assertEqual(r["navigation"],[]);self.p.discard_local(k)
  self.mismatch=False;k,r=self.observe();self.route=2
  with self.assertRaises(PermissionError):self.follow(k)
  self.route=1;n=self.follow(k);self.route=2
  with self.assertRaises(PermissionError):self.p.choose_local(n,NEXT,"Python")
