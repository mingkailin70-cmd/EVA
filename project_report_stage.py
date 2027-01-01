"""Host-only continuation of a delivered knowledge result into a report.

The host supplies the actual reserved ExcerptCopy, selected source references
and its current-run guard. The model selects a tool name, never a path,
receipt, source reference, confirmation token or write operation.
"""
from copy import deepcopy
from threading import RLock
from goal_host import Denied
from kb_excerpt_copy import ExcerptCopy
from evidence_version_review import EvidenceReceipt

REPORT_PREVIEW = "project.report_preview"


class ReportStage:
    def __init__(self, offer, owner, refs, current):
        if (type(offer) is not ExcerptCopy or not callable(current)
                or type(refs) is not list or not 1 <= len(refs) <= 3
                or any(type(ref) is not str for ref in refs)
                or len(set(refs)) != len(refs)):
            raise Denied()
        self._offer, self._owner, self._refs = offer, owner, tuple(refs)
        self._current, self._lock = current, RLock()
        self._preview = self._receipt = None
        self._state = "new"
        with self._lock, offer.lock:
            if offer.state != "read" or getattr(offer, "owner", None) != owner:
                raise Denied()
            self.guard()

    def guard(self):
        # 用户会话或原项目授权失效时，不得展示或继续写入。
        with self._lock, self._offer.lock:
            try:
                if (self._state not in ("new", "preview")
                        or self._offer.state != ("read" if self._state == "new" else "preview")
                        or self._current() is not True):
                    raise Denied()
                with self._offer.host.lock:
                    self._offer.check()
            except Exception:
                self.cancel()
                raise

    def steps(self):
        return {REPORT_PREVIEW: ((), self._build)}

    def _build(self):
        with self._lock:
            if self._state != "new":
                raise Denied()
            self.guard()
            try:
                self._preview = self._offer.preview(self._owner, list(self._refs))
                self._state = "preview"
                self.guard()
                return {"state": "awaiting_confirmation", "sources": len(self._refs), "writes": 0}
            except Exception:
                self.cancel()
                raise

    def host_review(self):
        with self._lock:
            if self._state != "preview":
                raise Denied()
            self.guard()
            # 仅可由可信宿主界面显示原预览，不输入模型。
            return deepcopy(self._preview)

    def confirm(self, owner, token, *, confirmed):
        # 不在 steps() 注册：仅宿主的用户确认处理可调用。
        with self._lock:
            if (self._state != "preview" or owner != self._owner
                    or type(token) is not str or token != self._preview["token"]
                    or type(confirmed) is not bool):
                raise Denied()
            if not confirmed:
                self.cancel()
                return {"state": "cancelled", "writes": 0}
            self.guard()
            self._state = "saving"
            try:
                result = self._offer.confirm(owner, token, return_receipt=True, commit_check=self._current)
                if type(result) is tuple and len(result) == 2:
                    saved, receipt = result
                    if (type(receipt) is EvidenceReceipt and saved.get("state") == "saved"
                            and saved.get("writes") == 1 and receipt.owner == owner
                            and receipt.filename == self._preview["filename"] == saved["filename"]
                            and receipt.report_sha256 == self._preview["sha256"] == saved["sha256"]
                            and receipt.artifact_instance):
                        self._receipt = receipt
                        self._state = "completed"
                        return dict(saved)
                # 可能已经写入但无法读回，不继续自动重试或谎称完成。
                self._state = "uncertain"
                return {"state": "unverified", "filename": self._preview["filename"]}
            except Exception:
                self._state = "failed"
                raise
            finally:
                self._preview = None
                self._offer.cancel()

    def host_receipt(self):
        with self._lock:
            if self._state != "completed" or self._current() is not True:
                raise Denied()
            return self._receipt

    def cancel(self):
        with self._lock:
            if self._state in ("new", "preview"):
                self._state = "cancelled"
                self._preview = None
                self._offer.cancel()
                return {"state": "cancelled", "writes": 0}
            return {"state": self._state}