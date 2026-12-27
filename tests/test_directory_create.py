from pathlib import Path
import tempfile,unittest
from directory_create import DirectoryCreate,dirname

class DirectoryCreateTests(unittest.TestCase):
    def test_root_identity_swap(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)/"root";root.mkdir()
            operation=DirectoryCreate("a",root,"new",lambda _:True)
            token=operation.preview("a")["token"]
            old=root.with_name("old");root.rename(old);root.mkdir()
            with self.assertRaises(PermissionError):operation.confirm("a",token)
            self.assertFalse((root/"new").exists());self.assertFalse((old/"new").exists())
    def test_names_and_token(self):
        for name in (".","..","NUL","COM¹","x:y","x/y","x\\y"," x","x ","C:\\temp"):
            with self.assertRaises(ValueError):dirname(name)
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);op=DirectoryCreate("a",root,"合成",lambda _:True)
            token=op.preview("a")["token"]
            with self.assertRaises(PermissionError):op.confirm("b",token)
            self.assertFalse((root/"合成").exists())
            self.assertEqual(op.confirm("a",token)["state"],"created")
            with self.assertRaises(PermissionError):op.confirm("a",token)
