from pathlib import Path
import tempfile,unittest
from project_files import open_checked,identity,Close,Refused
from registered_file_list import snapshot,MAX_ENTRIES

class DirectoryBound(unittest.TestCase):
    def test_bound_and_identity(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);h=open_checked(root,True)
            try: expected=identity(h)
            finally:Close(h)
            for i in range(MAX_ENTRIES):
                (root/f"{i}.txt").touch()
            data,_=snapshot(root,expected)
            self.assertEqual(len(data["files"]),MAX_ENTRIES)
            with self.assertRaises(Refused):snapshot(root,"wrong identity")
            (root/"one_more.txt").touch()
            with self.assertRaises(Refused):snapshot(root,expected)
