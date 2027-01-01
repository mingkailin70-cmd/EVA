"""Confirmed keyed comparison -> independently confirmed local report."""
from copy import deepcopy
from threading import RLock
from project_report import TempOutput, WriteUncertain
import keyed_comparison_report as report

TOOL = "project.comparison_report_preview"


class NumericReportStage:
    """Created only by ComparisonPreview's trusted delivery, never model arguments."""
    def __init__(self, offer, result, output, format_name):
        if type(output) is not TempOutput or format_name not in ("docx","xlsx"):
            raise PermissionError("report_output_scope")
        self.offer, self.output, self.format = offer, output, format_name
        self.project = offer.project
        self.scope = (offer.owner,self.project.key,self.project.generation,
                      offer.left,offer.right,offer.metric,offer.unit,offer.alignment)
        self.lock = RLock()
        self.state, self.preview, self.receipt = "new", None, None
        # 固定真实回执对应的内容摘要与原登记库连接；禁止关闭后另开租期。
        self.expected = report._draft(self.project,result,output,format_name)[0]["binding"]

    def current(self,*scope):
        o=self.offer
        return (scope == self.scope and self.state in ("new","preview","saving")
                and o.current(o.owner,o.epoch) is True
                and self.project.knowledge_version()==o.version
                and not self.project.closed)

    def guard(self):
        self.project.guard(self.project.ticket)
        if not self.current(*self.scope):raise PermissionError("comparison_report_scope_changed")

    def steps(self):
        return {TOOL:((),self.build)}

    def build(self):
        with self.lock:
            if self.state!="new":raise PermissionError("comparison_report_already_attempted")
            try:
                self.guard()
                o=self.offer
                self.preview=report.preview(self.project,self.project.ticket,o.left,o.right,
                        o.metric,o.unit,self.current,self.output,format_name=self.format,alignment=o.alignment)
                if self.preview["binding"][:-1]!=self.expected:
                    raise PermissionError("comparison_report_observation_changed")
                self.state="preview"
                self.guard()
                return {"state":"awaiting_confirmation","writes":0,"sources":2}
            except BaseException:
                self.cancel()
                raise

    def host_review(self):
        with self.lock:
            if self.state!="preview":raise PermissionError("comparison_report_not_prepared")
            try:self.guard()
            except BaseException:
                self.cancel();raise
            return deepcopy(self.preview)

    def confirm(self,owner,nonce,*,confirmed):
        with self.lock:
            if (self.state!="preview" or owner!=self.offer.owner or type(confirmed) is not bool
                    or type(nonce) is not str or nonce!=self.preview["binding"][-1]):
                raise PermissionError("comparison_report_confirmation")
            if not confirmed:return self.cancel()
            o=self.offer
            self.state="saving"
            try:
                self.guard()
                saved=report.save(self.project,self.project.ticket,o.left,o.right,o.metric,o.unit,
                        self.current,self.output,self.preview["binding"],lambda *b:b==self.preview["binding"],
                        format_name=self.format,alignment=o.alignment)
                if (type(saved) is not dict or saved.get("state")!="saved" or saved.get("writes")!=1
                        or saved.get("report_sha256")!=self.preview["sha256"]
                        or type(saved.get("bytes")) is not int or saved["bytes"]<=0
                        or type(saved.get("sha256")) is not str or len(saved["sha256"])!=64):
                    self.state="uncertain"
                    return {"state":"unverified"}
                self.receipt={k:saved[k] for k in ("filename","path","bytes","sha256","report_sha256")}
                self.receipt.update(left=o.left,right=o.right,alignment=o.alignment)
                self.state="completed"
                return {"state":"saved","filename":saved["filename"],"sha256":saved["sha256"],"writes":1}
            except WriteUncertain:
                self.state="uncertain"
                return {"state":"unverified"}
            except BaseException:
                self.state="failed"
                raise
            finally:
                self.preview=None
                self.project.close()

    def host_receipt(self):
        with self.lock:
            if self.state!="completed" or self.offer.current(self.offer.owner,self.offer.epoch) is not True:
                raise PermissionError("comparison_report_no_receipt")
            return deepcopy(self.receipt)

    def cancel(self):
        with self.lock:
            if self.state in ("new","preview"):
                self.state="cancelled"
                self.preview=None
                self.project.close()
                return {"state":"cancelled","writes":0}
            return {"state":self.state}
