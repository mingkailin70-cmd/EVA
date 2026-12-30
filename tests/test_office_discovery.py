import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import stat
from ports.desktop import office_discovery as office
from pathlib import Path
from ports.desktop.office_discovery import discover_office, capability_status


class OfficeDiscoveryTests(unittest.TestCase):
    def test_outside_tree_never_probed(self):
        with patch.object(office, "_canonical") as canonical:
            with self.assertRaises(ValueError):
                office._candidate(r"W:\Other\WINWORD.EXE", "WINWORD.EXE", [r"C:\Programs"], None)
            canonical.assert_not_called()

    def test_mapped_drive_never_touched(self):
        with patch.object(office, "_local_volume", return_value=False), \
                patch.object(Path, "lstat") as ls, patch.object(Path, "resolve") as resolve:
            with self.assertRaises(ValueError):
                office._canonical(r"W:\Programs\Microsoft Office\EXCEL.EXE")
            ls.assert_not_called()
            resolve.assert_not_called()

    def test_reparse_parent_never_followed(self):
        link=SimpleNamespace(st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
        with patch.object(office, "_local_volume", return_value=True), \
                patch.object(Path, "lstat", return_value=link) as ls, patch.object(Path, "resolve") as resolve:
            with self.assertRaises(ValueError):
                office._canonical(r"C:\Programs\Microsoft Office\EXCEL.EXE")
            ls.assert_called_once()
            resolve.assert_not_called()

    def test_identified_only_host(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve()
            folder=root/"Microsoft Office"/"root"/"Office16"
            folder.mkdir(parents=True)
            exe=folder/"WINWORD.EXE"
            exe.write_bytes(b"synthetic")
            result=discover_office(candidates=lambda x:[str(exe),str(exe)] if x=="WINWORD.EXE" else [],
                                   roots=lambda:[str(root)],signer=lambda p:True)
            self.assertEqual(result["word"]["status"],"identified")
            self.assertEqual(result["excel"]["status"],"unavailable")
            self.assertIn("sha256",result["word"])
            public=capability_status(result)
            self.assertEqual(public["word"],{"installation":"identified","uia_read":"unverified","uia_write":"unverified"})
            self.assertNotIn(str(exe),repr(public))

    def test_unverified_and_ambiguous(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve()
            folder=root/"Microsoft Office"
            folder.mkdir()
            exe=folder/"WINWORD.EXE"; exe.write_bytes(b"a")
            other=folder/"EXCEL.EXE"; other.write_bytes(b"b")
            outside=root/"POWERPNT.EXE"; outside.write_bytes(b"c")
            by={"WINWORD.EXE":[str(exe)], "EXCEL.EXE":[str(other),str(root/"EXCEL.EXE")],
                "POWERPNT.EXE":[str(outside)]}
            result=discover_office(candidates=lambda x:by[x],roots=lambda:[str(root)],signer=lambda p:False)
            self.assertEqual([r["status"] for r in result.values()],["unverified","ambiguous","unverified"])
            # 路径错误即使签名成功也拒绝，且不触发签名查询。
            calls=[]
            result=discover_office(candidates=lambda x:[str(outside)] if x=="POWERPNT.EXE" else [],
                                   roots=lambda:[str(root)],signer=lambda p:calls.append(p) or True)
            self.assertEqual(result["powerpoint"]["status"],"unverified")
            self.assertEqual(calls,[])

    def test_wrong_name_and_relative(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve()
            folder=root/"Microsoft Office";folder.mkdir()
            exe=folder/"other.exe";exe.write_bytes(b"x")
            calls=[]
            result=discover_office(candidates=lambda x:[str(exe)] if x=="WINWORD.EXE" else [x],
                                   roots=lambda:[str(root)],signer=lambda p:calls.append(p) or True)
            self.assertTrue(all(r["status"]=="unverified" for r in result.values()))
            self.assertEqual(calls,[])

    def test_changed_during_signature(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve()
            folder=root/"Microsoft Office";folder.mkdir()
            exe=folder/"WINWORD.EXE";exe.write_bytes(b"old")
            def change(p):
                p.write_bytes(b"new")
                return True
            result=discover_office(candidates=lambda x:[str(exe)] if x=="WINWORD.EXE" else [],
                                   roots=lambda:[str(root)],signer=change)
            self.assertEqual(result["word"]["status"],"unverified")

if __name__=="__main__": unittest.main()
