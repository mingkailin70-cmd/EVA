"""Host-only registered steps for an explicitly confirmed original-source claim."""
from copy import deepcopy
from ports.web.claim_review import compare

ORIGIN_REVIEW = "web.origin_review"
ORIGIN_CLAIM = "web.compare_claim"


class OriginClaimStage:
    def __init__(self, guard, review, pair, claim, infer):
        if not all(callable(fn) for fn in (guard, review, infer)):
            raise PermissionError("origin_claim_scope")
        self._check,self._read,self._infer=guard,review,infer
        self._pair,self._claim=pair,claim
        self._review=self._summary=self._result=None
        self._used=False
        self.guard()

    def guard(self):
        self._check()

    def steps(self):
        # 唯一已确认的来源复核与陈述依据绑定在宿主，调度器只收到摘要。
        return {ORIGIN_REVIEW:((),self._read_review),ORIGIN_CLAIM:((ORIGIN_REVIEW,),self._compare)}

    def _read_review(self):
        self.guard()
        if self._review is not None:raise PermissionError("origin_review_already_attempted")
        review=self._read()
        if type(self._pair) is not int or not 0<=self._pair<len(review["candidate_pairs"]):
            raise ValueError("invalid_comparison")
        self.guard()
        self._review=review
        self._summary=dict(state="observed",sources=len(review["observations"]),
                           candidatePairs=len(review["candidate_pairs"]),writes=0)
        return deepcopy(self._summary)

    def _compare(self, summary):
        self.guard()
        if self._used or self._review is None or summary!=self._summary:
            raise PermissionError("origin_claim_scope_changed")
        self._used=True
        def infer(prompt, raw):
            self.guard()
            return self._infer(prompt,raw)
        result=compare(self._review,self._pair,self._claim,infer)
        self.guard()
        self._result=result
        return self._result_summary()

    def _result_summary(self):
        return dict(state=self._result["verdict"],sources=len(self._result["evidence"]),
                    originStatus=self._result["origin_status"],factProven=False,writes=0)

    def host_claim_receipt(self):
        # 仅宿主接续使用：原用户陈述、所选来源对及实际分类回执。
        self.guard()
        if self._result is None:raise PermissionError("origin_claim_not_complete")
        return dict(claim=self._claim.strip(),pair=tuple(self._review["candidate_pairs"][self._pair]),result=deepcopy(self._result))

    def host_review(self):
        self.guard()
        if self._result is None:raise PermissionError("origin_claim_not_complete")
        return dict(deepcopy(self._result),toolReceipt=dict(completed=[ORIGIN_REVIEW,ORIGIN_CLAIM],result=self._result_summary()))
