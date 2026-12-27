from unittest import TestCase
from unittest.mock import patch
from tests import test_unknown_reader
import origin_reader
from source_receipt import event

class UnknownChallenge(TestCase):
    def test_generic_title_login_and_encoded_challenge(self):
        f=test_unknown_reader.UnknownTests(); f.setUp(); self.addCleanup(f.doCleanups)
        for marker in ('<input type=password>', '<input name="g-re&#99;aptcha-response">', '<iframe src="https://www.example.org/ch&#97;llenge-form"></iframe>'):
            def read(url,route,guard,explicit_host, *, marker=marker):
                guard(); h='<title>Welcome</title><p>Python matching public-looking landing text.</p>'+marker
                r=event(url,h.encode(),'TLSv1.3',b'cert',1,'article'); r.update(trust='origin_tls',redirects=0,peer='8.8.8.8');return h,r
            with self.subTest(marker=marker),patch.object(origin_reader,'_read',side_effect=read) as get:
                x=f.create()
                with self.assertRaisesRegex(OSError,'new_host_challenge'):x.confirm('alice', x.proposal)
                with self.assertRaises(PermissionError):x.confirm('alice',x.proposal)
                get.assert_called_once()
