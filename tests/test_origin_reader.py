import unittest
from unittest.mock import patch
import json

import origin_reader as reader


class OriginTest(unittest.TestCase):
    def test_only_approved_static_url(self):
        with patch.object(reader,"addresses") as resolve:
            for url in ("https://localhost/", "https://docs.python.org/?token=a",
                        "https://docs.python.org/#a", "https://docs.python.org.example.org/"):
                with self.assertRaises(PermissionError):
                    reader.read(url,(123,),lambda: None)
            resolve.assert_not_called()

    def test_cancel_before_dns(self):
        def cancel():
            raise PermissionError()
        with patch.object(reader.http.client,"HTTPSConnection") as conn:
            with self.assertRaises(PermissionError):
                reader.addresses("docs.python.org",(123,),cancel)
            conn.assert_not_called()

    def test_mixed_fake_or_wrong_dns(self):
        host="docs.python.org"
        with patch.object(reader.http.client,"HTTPSConnection") as conn:
            response=conn.return_value.getresponse.return_value
            response.status=200
            for name,ip in [(host,"198.18.0.2"),(host,"127.0.0.1"),("other.org","1.1.1.1")]:
                response.read.return_value=json.dumps(dict(Status=0,TC=False,
                    Question=[dict(name=name+".",type=1)],
                    Answer=[dict(type=1,data=a) for a in ("8.8.8.8",ip)])).encode()
                with self.assertRaises(OSError):
                    reader.addresses(host,(123,),lambda: None)
