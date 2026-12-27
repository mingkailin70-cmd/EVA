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
            root_id=self.root_id,file_id=self.source_id,sha256=self.sha,size=self.size,guard=live)
        response=dict(state="rename_undone" if self.undo else "renamed",sha256=self.sha,bytes=self.size)
        if not self.undo:response["local_receipt"]=receipt
        return response
