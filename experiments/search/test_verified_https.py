import unittest
from time import monotonic
from verified_https import read
class ReaderTest(unittest.TestCase):
    def setUp(self):
        self.calls=[]
    def run_read(self,resolver,send):
        def req(*args):
            self.calls.append(args[:3])
            return send(*args)
        return read("https://public.example.org/a",deadline=monotonic()+2,
            allowed_hosts={"public.example.org"},resolver=resolver,request=req)
    def test_fake_ip_stops_before_fetch(self):
        with self.assertRaises(ValueError):
            self.run_read(lambda h:["198.18.0.10"],lambda *_:None)
        self.assertEqual(self.calls,[])
    def test_redirect_revalidates_dns(self):
        feeds=iter([["8.8.8.8"],["127.0.0.1"]])
        with self.assertRaises(ValueError):
            self.run_read(lambda h:next(feeds),lambda *_:(302,"/b",""))
        self.assertEqual(len(self.calls),1)
    def test_redirect_unapproved_host_stops(self):
        with self.assertRaisesRegex(ValueError,"host_not_authorized"):
            self.run_read(lambda h:["8.8.8.8"],lambda *_:(302,"https://other.example.org/b",""))
        self.assertEqual(len(self.calls),1)
    def test_public_peer_and_two_hops(self):
        feeds=iter([(302,"/b",""),(200,None,"fixture")])
        out=self.run_read(lambda h:["8.8.8.8"],lambda *_:next(feeds))
        self.assertEqual(len(out.hops),2)
        self.assertEqual(out.html,"fixture")
        self.assertEqual([r[2] for r in self.calls],["8.8.8.8","8.8.8.8"])
