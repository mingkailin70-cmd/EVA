"""已确认副本的限定只读复用；不登记、不写入、不接受文件路径参数。"""
from contextlib import ExitStack
import hashlib
from pathlib import Path
from file_copy_port import pinned_bytes
from project_files import open_checked,Close,identity
from project_documents import DOCX_LIMIT,TXT_LIMIT,docx_segments
from text_line_copy import rows
from tool_run import ToolRun

COPY_RECEIPT='project.copy_receipt'
COPY_READ='project.read_generated_copy'


def read_copy(root, witness, first, count, guard, *, continuation=None):
    guard()
    # 固定目录和两个实际文件实体；源只用于版本摘要校验，不展示其正文。
    with ExitStack() as stack:
        h=open_checked(root,True);stack.callback(Close,h)
        if identity(h)!=witness['root_id']:raise PermissionError('copy_root_changed')
        s,source=stack.enter_context(pinned_bytes(root,witness['source']))
        t,target=stack.enter_context(pinned_bytes(root,witness['target']))
        if ((s,hashlib.sha256(source).hexdigest())!=(witness['source_id'],witness['source_sha256'])
                or (t,hashlib.sha256(target).hexdigest(),len(target))!=(witness['target_id'],witness['sha256'],witness['size'])):
            raise PermissionError('copy_artifact_changed')
        guard()
        result={}
        def observe():
            guard()
            return dict(state='verified_copy',sources=1,writes=0)
        def read(summary):
            guard()
            if summary!=dict(state='verified_copy',sources=1,writes=0):raise PermissionError('copy_read_dependency')
            suffix=Path(witness['target']).suffix.lower()
            if suffix=='.txt':
                if len(target)>TXT_LIMIT:raise ValueError('copy_text_bound')
                _,ranges=rows(target)
                selected=[('line',i,target[a:b].decode('utf-8')) for i,(a,b,_) in enumerate(ranges,1) if first<=i<first+count]
            elif suffix=='.docx':
                if len(target)>DOCX_LIMIT:raise ValueError('copy_docx_bound')
                selected=[(kind,n,text) for kind,n,text in docx_segments(target,literal_only=True) if kind=='paragraph' and first<=n<first+count]
            else:raise PermissionError('copy_artifact_type')
            if not selected:raise ValueError('copy_read_no_match')
            observations=[]
            for locator,n,text in selected:
                excerpt=text[:320]
                digest=hashlib.sha256(excerpt.encode()).hexdigest()
                observations.append(dict(locator=locator,number=n,quote=excerpt,sha256=digest,truncated=len(text)>len(excerpt)))
            result.update(state='literal_copy_readback',file=witness['target'],sha256=witness['sha256'],sourceSha256=witness['source_sha256'],first=first,count=count,observations=observations,writes=0,registered=False)
            guard()
            return dict(state='literal_copy_readback',observations=len(observations),writes=0,registered=False)
        steps={COPY_RECEIPT:((),observe),COPY_READ:((COPY_RECEIPT,),read)}
        run=ToolRun(steps,steps,guard);run.dispatch(run.plan([COPY_READ]));guard()
        result['toolReceipt']=dict(completed=list(run.results),result=run.results[COPY_READ])
        # 受信后续动作仍在同一源/副本固定句柄范围内。
        return continuation(result) if continuation is not None else result
