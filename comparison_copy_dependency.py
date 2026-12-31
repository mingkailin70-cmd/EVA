"""Host-only comparison dependency fence; no new permission or HTTP action."""
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
import hashlib
import os
import time
from project_numeric_compare import deliver_numeric_comparison
from file_copy_port import pinned_bytes
from xlsx_numeric_copy import NumericXlsxCopy

@dataclass(frozen=True)
class ComparisonReceipt:
    store: object
    owner: str
    project: str
    generation: str
    root: Path
    root_id: str
    sources: tuple
    left: tuple
    right: tuple
    metric: str
    unit: str
    deltas: tuple

def capture_comparison(project,ticket,left,right,metric,unit,current):
    """Capture an immutable dependency from the actual consent-gated observation."""
    def capture(result):
        pin=project.files.pin
        _,_,catalog=project.store.source_catalog(project.owner)
        sources=[]
        for sel in (left,right):
            matches=[f["file"] for f in catalog["files"]
                     if (f["fileId"],f["sha256"])==sel[:2]]
            if len(matches)!=1:raise PermissionError("comparison_source_changed")
            name=matches[0];source=pin.sources[name]
            if source["sha256"]!=sel[1]:raise PermissionError("comparison_source_changed")
            sources.append((name,source["instance"],source["sha256"]))
        # 仅固化授权数值和位置，不传送未选内容。
        receipt=ComparisonReceipt(project.store,project.owner,project.key,project.generation,
            pin.root,pin.root_identity,tuple(sources),left,right,metric,unit,
            tuple((p["leftRow"],p["rightRow"],p.get("delta")) for p in result["pairs"]))
        project.guard(ticket)
        return result,receipt
    return deliver_numeric_comparison(project,ticket,left,right,metric,unit,current,capture)

@dataclass(frozen=True)
class ComparisonWriteCommit:
    receipt: ComparisonReceipt
    offset: int
    task: str
    target: str
    sheet: str
    cell: str
    current: object

    def binding(self):
        r=self.receipt
        if type(self.offset) is not int or not 0<=self.offset<len(r.deltas):
            raise PermissionError("comparison_pair")
        value=r.deltas[self.offset][2]
        if type(value) is not str or r.right[2]!=self.sheet or r.left[2] is not None:
            raise PermissionError("comparison_pair")
        return (r.owner,r.project,r.generation,r.left,r.right,r.metric,r.unit,
                r.deltas[self.offset],self.task,self.target,self.sheet,self.cell,value)

    @contextmanager
    def hold(self,copying,owner,task,scope):
        """Hold both exact NTFS source handles through the existing confirmed publication."""
        r=self.receipt;binding=self.binding()
        if (type(r) is not ComparisonReceipt or type(copying) is not NumericXlsxCopy
            or type(scope) is not tuple or len(scope)!=6
            or scope[:4]!=(r.owner,r.project,r.generation,r.root_id)
            or owner!=r.owner or task!=self.task or copying.root!=r.root
            or copying.root_id!=r.root_id or copying.source!=r.sources[1][0]
            or copying.source_id!=r.sources[1][1] or copying.sha!=r.sources[1][2]
            or copying.target!=self.target or copying.grant["sheet"]!=self.sheet
            or copying.cell!=self.cell or copying.new!=binding[-1]
            or not callable(self.current)):
            raise PermissionError("comparison_write_binding")
        old=copying.current
        def native_current(who):
            return (who==r.owner and old(who) and r.store.current(r.owner,r.project,r.generation)
                    and os.environ.get("EVA_XLSX_NUMERIC_COPY")=="1"
                    and time.monotonic()<copying.until)
        def live(who):
            # A comparison check can outlive the native grant or registry
            # version. Revalidate before the staged file becomes visible.
            return native_current(who) and self.current(*binding) is True and native_current(who)
        if not live(owner):raise PermissionError("comparison_write_scope")
        with ExitStack() as stack:
            # 两源仅共享读，在提交期间禁止通常写入及删除。
            for name,witness,expected in r.sources:
                instance,raw=stack.enter_context(pinned_bytes(r.root,name))
                if (instance,hashlib.sha256(raw).hexdigest())!=(witness,expected):
                    raise PermissionError("comparison_source_changed")
            copying.current=live
            try:
                copying.guard()
                yield
            finally:
                copying.current=old
