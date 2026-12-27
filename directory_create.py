"""已登记根内的一次性单层空目录创建。不会覆盖或自动撤回。"""
import os
import re
import secrets
import threading
import time

from project_files import approved_root, open_checked, Close, identity


def dirname(name):
    if (not isinstance(name,str) or not 1<=len(name)<=100
            or name.strip()!=name or not re.fullmatch(r"[\w ()-]+",name)
            or name.upper() in {"CON","PRN","AUX","NUL",
                    *(f"COM{i}" for i in "123456789¹²³"),
                    *(f"LPT{i}" for i in "123456789¹²³")}):
        raise ValueError("unsafe_directory_name")
    return name


class DirectoryCreate:
    def __init__(self,owner,root,name,current):
        self.owner,self.root,self.name,self.current=owner,approved_root(root),dirname(name),current
        self.lock=threading.Lock()
        self.until=time.monotonic()+60
        self.token=secrets.token_urlsafe(24)
        self.guard()
        h=open_checked(self.root,True)
        try:
            self.root_id=identity(h)
            if os.path.lexists(self.root/self.name):
                raise FileExistsError("directory_exists")
        finally:
            Close(h)

    def guard(self):
        if time.monotonic()>=self.until or not self.current(self.owner):
            raise PermissionError("directory_scope")

    def preview(self,owner):
        with self.lock:
            if owner!=self.owner or not self.token:
                raise PermissionError()
            self.guard()
            return dict(target=self.name,token=self.token)

    def confirm(self,owner,token):
        with self.lock:
            if owner!=self.owner or not self.token or token!=self.token:
                raise PermissionError()
            self.token=None
        self.guard()
        h=open_checked(self.root,True)
        try:
            if identity(h)!=self.root_id:
                raise PermissionError("root_changed")
            self.guard()
            dest=self.root/self.name
            os.mkdir(dest)  # 一个新目录；Windows 已存在则拒绝，不会覆盖。
            child=open_checked(dest,True)
            try:
                # 创建后仅检查刚创建的目录；异常结果不能承诺未写入。
                with os.scandir(dest) as entries:
                    if next(entries,None) is not None:
                        raise OSError("directory_not_empty")
            finally:
                Close(child)
            return dict(state="created",filename=self.name,writes=1)
        finally:
            Close(h)
