"""True Win32 synthetic windows on a detached desktop; never switch input desktop."""
from contextlib import closing
from pathlib import Path
import ctypes as c
from ctypes import wintypes as w
import queue
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid

from goal_host import Denied, GoalHost
from index_jobs import IndexJobs
from ports.desktop import desktop_port as native
from ports.environment import registered_window_session as window

u=c.WinDLL("user32",use_last_error=True)
for name,args,result in (
    ("CreateDesktopW",[w.LPCWSTR,w.LPCWSTR,w.LPVOID,w.DWORD,w.DWORD,w.LPVOID],w.HANDLE),
    ("SetThreadDesktop",[w.HANDLE],w.BOOL),
    ("CloseDesktop",[w.HANDLE],w.BOOL),
    ("CreateWindowExW",[w.DWORD,w.LPCWSTR,w.LPCWSTR,w.DWORD,c.c_int,c.c_int,c.c_int,c.c_int,w.HWND,w.HMENU,w.HINSTANCE,w.LPVOID],w.HWND),
    ("ShowWindow",[w.HWND,c.c_int],w.BOOL),
    ("SetWindowTextW",[w.HWND,w.LPCWSTR],w.BOOL),
    ("DestroyWindow",[w.HWND],w.BOOL),
):
    f=getattr(u,name);f.argtypes=args;f.restype=result


class RegisteredWindowSessionTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(temp.cleanup)
        def connect():
            db=sqlite3.connect(Path(temp.name)/"host.sqlite",timeout=2)
            db.row_factory=sqlite3.Row
            return db
        self.connect=connect
        self.host=GoalHost(connect)
        self.jobs=IndexJobs(connect,connect,self.host,None)
        with closing(connect()) as db,db:
            db.executescript("""CREATE TABLE memory_access(session TEXT PRIMARY KEY);
                CREATE TABLE memory_acl_epoch(session TEXT PRIMARY KEY,rev INTEGER NOT NULL);
                INSERT INTO memory_access VALUES('alice');
                INSERT INTO memory_acl_epoch VALUES('alice',1);""")
        self.registry=None

    def isolated(self, exercise):
        desktop=u.CreateDesktopW("EVA-Window-Test-"+uuid.uuid4().hex,None,None,0,0x01ff,None)
        if not desktop:
            self.fail("isolated desktop cannot be created: "+str(c.get_last_error()))
        errors=queue.Queue()
        def worker():
            try:
                if not u.SetThreadDesktop(desktop):
                    raise c.WinError(c.get_last_error())
                exercise()
            except BaseException as error:
                errors.put(error)
        t=threading.Thread(target=worker)
        t.start();t.join(15)
        self.assertFalse(t.is_alive(),"detached test thread did not finish")
        self.assertTrue(u.CloseDesktop(desktop),"detached desktop handle not released after thread exit")
        if not errors.empty():
            raise errors.get()

    def synthetic(self):
        hwnd=u.CreateWindowExW(0,"STATIC","EVA synthetic only",0x00CF0000,
                               0,0,320,100,None,None,None,None)
        self.assertTrue(hwnd)
        u.ShowWindow(hwnd,4)  # SW_SHOWNOACTIVATE; no SwitchDesktop or SetForegroundWindow.
        return hwnd

    def session(self,hwnd):
        # Foreground selection is the test seam; all window identity fields are
        # obtained from actual Win32 process/window APIs on our detached desktop.
        with patch.object(native.u,"GetForegroundWindow",return_value=hwnd):
            identity=native.window_identity(hwnd)
        self.registry=(identity,"registered-rev-1")
        def registered(*scope):
            return self.registry if scope==("alice","session","task","synthetic-window") else None
        s=window.RegisteredWindowSession(self.jobs,"alice","session","task",registered)
        with patch.object(native,"window_identity",side_effect=AssertionError("preview is metadata only")):
            p=s.preview("synthetic-window")
        self.assertNotIn("image",p)
        with patch.object(native.u,"GetForegroundWindow",return_value=hwnd):
            token=s.decide(p["nonce"],confirmed=True)["token"]
        return s,token

    def test_actual_title_change_and_real_detached_background_revocation(self):
        def exercise():
            hwnd=self.synthetic()
            s=None
            try:
                self.assertNotEqual(native.u.GetForegroundWindow(),hwnd)
                s,token=self.session(hwnd)
                seen=[]
                send=lambda item:(seen.append(item),1)[1]
                with patch.object(native.u,"GetForegroundWindow",return_value=hwnd):
                    self.assertEqual(s.check(token,send),{"state":"observed"})
                    self.assertEqual(seen[0]["title"],"EVA synthetic only")
                    self.assertTrue(u.SetWindowTextW(hwnd,"EVA changed title"))
                    self.assertEqual(s.check(token,send),{"state":"title_changed"})
                    self.assertEqual(seen[1]["title"],"EVA changed title")
                    self.assertEqual(s.check(token,send),{"state":"unchanged"})
                # Actual OS foreground result is outside the detached test window.
                # No title or process identity of that other foreground is read.
                with patch.object(window,"_title",side_effect=AssertionError("background title read")):
                    self.assertEqual(s.check(token,send),{"state":"foreground_left"})
                self.assertEqual(len(seen),3)
                self.assertNotIn("title",seen[-1])
                self.assertNotIn("image",str(seen))
                self.assertIsNone(s.active)
                with patch.object(native.u,"GetForegroundWindow",return_value=hwnd):
                    with self.assertRaises(Denied):
                        s.check(token,send)
            finally:
                if s:s.close()
                u.DestroyWindow(hwnd)
        self.isolated(exercise)

    def test_actual_visibility_destroy_acl_and_registry_revocation(self):
        def exercise():
            for terminal in ("window_hidden","window_closed"):
                hwnd=self.synthetic()
                s=None
                try:
                    s,token=self.session(hwnd)
                    if terminal=="window_hidden":
                        u.ShowWindow(hwnd,0)
                    else:
                        self.assertTrue(u.DestroyWindow(hwnd))
                    seen=[]
                    with patch.object(native.u,"GetForegroundWindow",return_value=hwnd),patch.object(window,"_title",side_effect=AssertionError("terminal title read")):
                        actual=s.check(token,lambda x:(seen.append(x),1)[1])
                    self.assertEqual(actual,{"state":terminal})
                    self.assertNotIn("title",seen[0])
                    self.assertIsNone(s.active)
                finally:
                    if s:s.close()
                    u.DestroyWindow(hwnd)
            hwnd=self.synthetic()
            s=None
            try:
                s,token=self.session(hwnd)
                original=window._title
                def lose_scope(h):
                    actual=original(h)
                    self.registry=(self.registry[0],"new-revision")
                    return actual
                with patch.object(native.u,"GetForegroundWindow",return_value=hwnd),patch.object(window,"_title",side_effect=lose_scope):
                    with self.assertRaises(Denied):
                        s.check(token,lambda _:self.fail("revoked title delivered"))
                self.assertIsNone(s.active)
                s.close()
                s,token=self.session(hwnd)
                with closing(self.connect()) as db,db:
                    db.execute("DELETE FROM memory_access")
                    db.execute("UPDATE memory_acl_epoch SET rev=rev+1")
                with patch.object(window,"_visibility",side_effect=AssertionError("ACL-revoked OS access")):
                    with self.assertRaises(Denied):
                        s.check(token,lambda _:self.fail("ACL-revoked delivery"))
                self.assertIsNone(s.active)
            finally:
                if s:s.close()
                u.DestroyWindow(hwnd)
        self.isolated(exercise)


if __name__=="__main__":
    unittest.main()
