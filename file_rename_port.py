"""Host-only single-use authorization adapter for the existing native rename helper."""
import os
from file_copy_port import FileCopy
from native_file_rename import rename_verified

class FileRename(FileCopy):
    def __init__(self,owner,root,source,target,current,*,undo=None):
        if os.environ.get("EVA_FILE_RENAME")!="1":raise PermissionError("rename_disabled")
        super().__init__(owner,root,source,target,current)
        self.rename_operation=True
        self.undo=undo is not None
        if undo is not None:
            if (undo["state"]!="renamed" or undo["source"]!=target or undo["target"]!=source
                    or undo["root_id"]!=self.root_id or undo["file_id"]!=self.source_id
                    or undo["sha256"]!=self.sha or undo["size"]!=self.size):
                raise PermissionError("rename_undo_identity")
    def preview(self,owner):
        return dict(super().preview(owner),method="rename_undo" if self.undo else "rename")
    def confirm(self,owner,token):
        with self.lock:
            if owner!=self.owner or not self.token or token!=self.token:raise PermissionError()
            self.token=None
        def live():
            self.guard()
            return True
        receipt=rename_verified(root=self.root,source=self.source,target=self.target,
            root_id=self.root_id,file_id=self.source_id,sha256=self.sha,size=self.size,guard=live,source_check=self.source_check)
        response=dict(state="rename_undone" if self.undo else "renamed",sha256=self.sha,bytes=self.size)
        if not self.undo:response["local_receipt"]=receipt
        return response


def recovery_name(name):
    # Same-directory recovery is non-destructive, never overwrites an existing path.
    from pathlib import Path
    from file_copy_port import filename
    name=Path(filename(name))
    tail=" (undo copy)"+name.suffix
    return filename(name.stem[:120-len(tail)].rstrip(" .")+tail)


class FileCopyUndo(FileRename):
    """仅收回本次普通复制生成的副本，保留可恢复名称。"""
    def __init__(self,owner,root,source,target,current,receipt):
        if (os.environ.get("EVA_FILE_COPY_UNDO")!="1" or source!=receipt["target"]
                or target!=recovery_name(source) or target.casefold()==receipt["source"].casefold()):
            raise PermissionError("copy_undo_scope")
        super().__init__(owner,root,source,target,current)
        if (receipt["root_id"],receipt["file_id"],receipt["sha256"],receipt["size"])!=(self.root_id,self.source_id,self.sha,self.size):
            raise PermissionError("copy_undo_identity")
    def guard(self):
        if os.environ.get("EVA_FILE_COPY_UNDO")!="1" or os.environ.get("EVA_FILE_RENAME")!="1":
            raise PermissionError("copy_undo_disabled")
        super().guard()
    def preview(self,owner):
        return dict(super().preview(owner),method="copy_undo")
    def confirm(self,owner,token):
        response=super().confirm(owner,token)
        response.pop("local_receipt",None)
        response["state"]="copy_undone"
        return response
