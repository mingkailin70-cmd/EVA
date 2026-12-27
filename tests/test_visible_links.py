"""Static HTML anchor observations, native scope and receipt only; no network."""
import os
from unittest import TestCase
from unittest.mock import patch
import public_web as web
import origin_reader
from source_receipt import event,digest
from ports.web import visible_links
from ports.web.unknown_native import NativeUnknownPicker

URL="https://www.example.org/guide"
NEXT="https://www.example.org/next"
HTML="""<title>Guide</title><main><p>Python documentation with fixture original passage.</p>
<a href="/next">Read <span>next</span><span hidden> secret</span></a>
<a href="/next">duplicate</a><a href="https://www.example.org/other.html">Public other</a>
<a href="/hidden" hidden>hidden1</a><div hidden><a href="/hidden2">hidden2</a></div>
<div aria-hidden="true"><a href="/hidden3">hidden3</a></div><div inert><a href="/hidden4">hidden4</a></div>
<div style="display:/*c*/none !important"><a href="/hidden5">hidden5</a></div>
<a class="sr-only" href="/hidden6">hidden6</a><details><a href="/hidden7">hidden7</a></details>
<template><a href="/hidden8">hidden8</a></template><form><a href="/hidden9">hidden9</a></form>
<a href="/only-hidden"><span style="visibility:hidden">not visible text</span></a>
<a href="/image-only"><img alt="not a visible text anchor"></a><a title="label" href="/attr-only"></a>
<a href="/login">login</a><a href="/account/profile">private</a><a href="/api/public">api</a>
<a href="/foo?bar=1">query</a><a href="http://www.example.org/n">http</a>
<a href="https://other.org/page">cross origin</a><a href="/file" download>download</a>
<a href="/effect" onclick="return false">active link</a><a href="javascript:alert(1)">script link</a>
<a href="/bad"><a href="/nested">nested</a></a></main>"""
NEXT_HTML='<title>Next</title><p>Python next independently confirmed content is here.</p>'


def receipt(url,html):
    r=event(url,html.encode(),"TLSv1.3",b"fixture",1,"article")
    return dict(r,trust="origin_tls",redirects=0)


class VisibleLinkTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{"EVA_VISIBLE_LINK_NAVIGATION":"1"}))
    def test_static_titles_and_explicit_hidden_paths(self):
        details=visible_links.observations(URL,HTML,receipt(URL,HTML),lambda:None)
        self.assertEqual([(p["title"],p["url"]) for p in details],[("Read next",NEXT),("Public other","https://www.example.org/other.html")])
        self.assertEqual(details[0]["title_sha256"],digest(b"Read next"))
        self.assertEqual(details[0]["parent_body_sha256"],digest(HTML.encode()))
        self.assertEqual(details[0]["parent_url"],URL)
    def test_receipt_and_disabled_scope(self):
        good=receipt(URL,HTML)
        for bad,html in [(dict(good,trust="unverified_proxy"),HTML),(dict(good,redirects=1),HTML),(good,HTML+'x'),(receipt(URL,HTML+'<base href="/foo/">'),HTML+'<base href="/foo/">'),(receipt(URL,HTML+'<meta http-equiv=" refresh " content="0;url=/other">'),HTML+'<meta http-equiv=" refresh " content="0;url=/other">')]:
            with self.subTest(html=html[-30:]):self.assertEqual(visible_links.observations(URL,html,bad,lambda:None),[])
        with patch.dict(os.environ,{"EVA_VISIBLE_LINK_NAVIGATION":"0"}):
            self.assertEqual(visible_links.observations(URL,HTML,good,lambda:None),[])
    def test_followup_exact_and_cancel_before_network(self):
        picker=NativeUnknownPicker();calls=[]
        def read(url,route,guard,*,explicit_host):
            guard();calls.append(url)
            html=HTML if url==URL else NEXT_HTML
            return html,receipt(url,html)
        with patch.object(web,"network",return_value=(1,)),patch.object(origin_reader,"_read",read):
            key=picker.request("owner",{"action":"offer"})["id"]
            proposal=picker.choose_local(key,URL,"Python");self.assertEqual(calls,[])
            first=picker.confirm_local(key,proposal);self.assertEqual(calls,[URL])
            with self.assertRaises(ValueError):picker.request("owner",dict(action="offer_navigation",id=key,index=0,url=NEXT))
            selected=picker.request("owner",dict(action="offer_navigation",id=key,index=0))["id"]
            self.assertEqual(picker.selected_link(selected),first["navigation_details"][0]);self.assertEqual(calls,[URL])
            with self.assertRaises(PermissionError):picker.choose_local(selected,URL,"Python")
            p=picker.choose_local(selected,NEXT,"Python");self.assertEqual(calls,[URL])
            picker.request("owner",dict(action="cancel",id=selected))
            with self.assertRaises(PermissionError):picker.confirm_local(selected,p)
            self.assertEqual(calls,[URL])
