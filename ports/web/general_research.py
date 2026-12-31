"""Generic staged Bing research. Host confirmation and observed-source selection only.
No direct navigation or verified citations from unverified proxy."""
from dataclasses import dataclass
from copy import deepcopy
from hashlib import sha256
from threading import Event,RLock,Lock
from urllib.parse import urlsplit,quote
import time,secrets,re
import public_web as web
import source_receipt as provenance
from tool_run import ToolRun
from .web_session import WebTools
from .origin_summary import overlap_keys
# Independently reviewed public reader hosts from prior actual evidence; never infer new host permission.
# The exact reader list lives in public_web, shared with the established search path.
def digest(s):return sha256(s.encode("utf8")).hexdigest()
def clean_queries(queries):
    if type(queries) not in (list,tuple) or not 1<=len(queries)<=3:raise PermissionError("bounded_queries_required")
    out=tuple(" ".join(q.split()) for q in queries if type(q) is str and not any(ord(ch)<32 for ch in q))
    if len(out)!=len(queries) or len(set(out))!=len(out) or any(not 2<=len(q)<=100 or "://" in q for q in out):raise PermissionError("invalid_public_query")
    return out
def scope_ok(owner,session,task,current):
    if any(type(s) is not str or not 1<=len(s)<=96 for s in (owner,session,task)) or not callable(current) or current(owner,session,task) is not True:raise PermissionError("authenticated_scope_required")
def prepare_queries(owner,queries,*,session,task,current):
    """Trusted host only: bind exact query proposal to the complete authenticated scope."""
    scope_ok(owner,session,task,current)
    q=clean_queries(queries);tool=WebTools();ticket=tool.prepare(owner,q,())
    tool._general_binding=(owner,session,task,current,ticket["id"])
    scope_ok(owner,session,task,current)
    return tool,ticket
@dataclass(eq=False,frozen=True)
class SourceProposal:
    nonce:str
    owner:str
    session:str
    task:str
    selected:tuple
    terms:tuple
    topic:str
    visual:bool=False
    cache_retry:bool=False
@dataclass(eq=False,frozen=True)
class FollowupProposal:
    nonce:str
    query:str

class NamesStage:
    """Thin outer host view of actual existing ToolRun, no model raw arguments/results."""
    def __init__(self,session,steps,kind):
        self._scope=session;self.owner=session.owner;self.session=session.session;self.task=session.task;self.kind=kind
        self.run=ToolRun(tuple(steps),steps,session.guard);self.lock=Lock();self._claimed=False
    def guard(self):self._scope.guard()
    def cancel(self):self._scope.cancel()
    def matches_desktop(self,p):return getattr(p,"session",None)==self.session and getattr(p,"task",None)==self.task and getattr(p,"owner",self.owner)==self.owner
    def steps(self):
        """Optional HostRun seam: once-only actual delegate graph, host chooses stage."""
        with self.lock:
            self.guard()
            if self._claimed or self.run.results:raise PermissionError("stage_already_used")
            self._claimed=True
            return {n:(tuple(deps),lambda *_,n=n:self.advance([n]) and {"completed":n}) for n,(deps,_) in self.run.steps.items()}
    def host_review(self):
        self.guard()
        if set(self.run.results)!=set(self.run.steps):raise PermissionError("stage_incomplete")
        return {"web.general.discovery":self._scope.host_discovery()} if self.kind=="discovery" else {"web.general.compare":self._scope.host_review()}
    def _frame(self):
        self._scope.guard();r=self.run
        return {"available":[n for n,(deps,_) in r.steps.items() if n not in r.results and set(deps)<=r.results.keys()],"completed":list(r.results)}
    def frame(self):
        with self.lock:
            try:return self._frame()
            except Exception:self._scope.cancel();raise
    def advance(self,names):
        if not self.lock.acquire(False):raise PermissionError("research_worker_busy")
        try:self._scope.guard();self.run.dispatch(names);return self._frame()
        except Exception:self._scope.cancel();raise
        finally:self.lock.release()
class GeneralBingSession:
    """Only authenticated host creates this after explicit exact public query consent."""
    def __init__(self,owner,session,task,current,tool,exact_confirmed_ticket):
        scope_ok(owner,session,task,current)
        t=deepcopy(exact_confirmed_ticket);q=clean_queries(t.get("queries"))
        binding=getattr(tool,"_general_binding",None)
        if (not isinstance(binding,tuple) or len(binding)!=5 or binding[:3]!=(owner,session,task)
                or binding[3] is not current or binding[4]!=t.get("id")):
            raise PermissionError("exact_host_scope_ticket_required")
        if t.get("engine")!="Bing" or t.get("urls")!=[] or t["queries"]!=list(q) or t.get("max_reads")!=4 or t.get("seconds")!=115:raise PermissionError("exact_discovery_ticket_required")
        self.owner=owner;self.session=session;self.task=task;self.current=current;self.tool=tool;self.key=t["id"];self.queries=q;self.route=web.network();self.deadline=time.monotonic()+115
        self.stop=Event();self.lock=RLock();self.attempts={};self.hits={};self.searches={};self.parsed_by_query={};self.reads={};self.read_attempts={};self.stages=[];self.proposal=None;self.confirmed=False;self.comparison=None;self.selected_urls=();self._retry_page=None
        tool.confirm(owner,t)
        try:self.guard()
        except Exception:self.cancel();raise
    def guard(self):
        if self.stop.is_set():raise PermissionError("research_revoked")
        try:
            if time.monotonic()>=self.deadline:raise PermissionError("research_expired")
            scope_ok(self.owner,self.session,self.task,self.current)
            if web.network()!=self.route:raise OSError("network_changed_new_confirmation")
            # Recheck after route lookup: it may finish after revocation or expiry.
            scope_ok(self.owner,self.session,self.task,self.current)
            if self.stop.is_set() or time.monotonic()>=self.deadline:raise PermissionError("research_expired_or_revoked")
        except Exception:self.cancel();raise
    def _search(self,q):
        self.guard()
        if q not in self.queries or q in self.attempts:raise PermissionError("query_replay_or_not_approved")
        self.attempts[q]="unknown_sent_no_replay"
        result=self.tool.search(self.owner,self.key,q);self.guard()
        r=result["receipt"];expected=web.ENGINES["Bing"]+quote(q,safe="")
        if not provenance.valid(r,expected,"search") or result.get("sources")!=[]:raise ValueError("search_receipt")
        with self.lock:
            self.guard()
            self.parsed_by_query[q]=[]
            for h in result["hits"][:12]:
                url=h["url"];host=urlsplit(url).hostname
                if web.normalized(url)!=url or host!=h["host"] or not isinstance(h["title"],str):continue
                publisher=web.approved_reader_publisher(host)
                truncated=web.truncated_url(url)
                reason=web.candidate_reason(url, True, approved_only=True, has_link=bool(h.get("link")))
                safe=reason is None
                self.parsed_by_query[q].append({"url":url,"title":h["title"][:160],"host":host,"eligible":safe})
                if any(x["url"]==url for x in self.hits.values()):continue
                key=secrets.token_urlsafe(16)
                # 同发布方仅分组，不代表独立证据。
                duplicate=next((x["id"] for x in self.hits.values()
                                if publisher is not None and x["publisher"]==publisher),None)
                self.hits[key]={"id":key,"url":url,"title":h["title"][:160],"host":host,"publisher":publisher,"query":q,"search_sha256":r["digest"],"eligible":safe,"truncated":truncated,"provider_opaque":h.get("link") if safe else None,
                                "read_state":"candidate" if safe else "unreadable",
                                "read_reason":reason,"duplicate_publisher_of":duplicate}
            self.attempts[q]="complete";self.searches[q]=deepcopy(r)
        return {"state":"discovered","query_number":self.queries.index(q)+1}
    def discovery(self):
        self.guard()
        if self.stages:raise PermissionError("discovery_already_registered")
        steps={}
        for i,q in enumerate(self.queries,1):
            deps=() if i==1 else (f"web.general.search.{i-1}",)
            steps[f"web.general.search.{i}"]=(deps,lambda *_,q=q:self._search(q))
        stage=NamesStage(self,steps,'discovery');self.stages.append(stage);return stage
    def prepare_followup(self,owner,query):
        self.guard()
        q=clean_queries([query])[0]
        with self.lock:
            if (owner!=self.owner or len(self.queries)!=1 or q in self.queries
                    or set(self.searches)!=set(self.queries) or self.proposal is not None
                    or getattr(self,"_followup",None) is not None or getattr(self,"_baidu_attempted",False)):
                raise PermissionError("followup_unavailable")
            self._followup=FollowupProposal(secrets.token_urlsafe(16),q)
            return self._followup

    def confirm_followup(self,owner,proposal):
        self.guard()
        with self.lock:
            if (owner!=self.owner or type(proposal) is not FollowupProposal or proposal is not getattr(self,"_followup",None) or len(self.queries)!=1
                    or self.proposal is not None or getattr(self,"_baidu_attempted",False)):
                raise PermissionError("followup_confirmation")
            self.tool.extend_query(owner,self.key,proposal.query)
            self.queries=self.queries+(proposal.query,)
            # 旧百度预览未确认，由明确第二轮替代，旧票据不再可用。
            self._baidu_proposal=None
            stage=NamesStage(self,{"web.general.search.2":((),lambda *args:self._search(proposal.query))},'discovery')
            self.stages.append(stage)
            return stage

    def host_discovery(self):
        self.guard()
        with self.lock:
            self.guard()
            if set(self.searches)!=set(self.queries):raise PermissionError("discovery_incomplete")
            result={"hits":[{k:v for k,v in x.items() if k!="provider_opaque"} for x in self.hits.values()],"search_receipts":deepcopy(self.searches),"parsed_candidates_by_query":deepcopy(self.parsed_by_query),"trust":"unverified_proxy","sources":[]}
            self.guard()
            return result
    def prepare_sources(self,owner,ids,terms,topic,*,visual=False,cache_retry=False):
        self.guard()
        if owner!=self.owner or self.proposal is not None or set(self.searches)!=set(self.queries) or type(ids) not in (tuple,list) or not 1<=len(ids)<=2 or len(set(ids))!=len(ids):raise PermissionError("host_source_selection_required")
        if type(cache_retry) is not bool or (cache_retry and len(ids)!=1) or type(visual) is not bool or type(terms) not in (tuple,list) or not 1<=len(terms)<=4 or any(type(t) is not str or not 1<=len(t.strip())<=60 or any(ord(c)<32 for c in t) for t in terms) or type(topic) is not str or not 1<=len(topic.strip())<=200:raise ValueError("bounded_topic_terms")
        with self.lock:
            self.guard()
            if self.proposal is not None or self.confirmed:raise PermissionError("selection_already_prepared")
            if any(i not in self.hits or not self.hits[i]["eligible"] for i in ids):raise PermissionError("source_not_observed_or_unapproved_host")
            if len({self.hits[i]["publisher"] for i in ids})!=len(ids):raise PermissionError("distinct_publishers_required")
            selected=tuple((i,self.hits[i]["url"],self.hits[i]["search_sha256"],self.hits[i]["query"],self.hits[i]["publisher"]) for i in ids)
            self.proposal=SourceProposal(secrets.token_urlsafe(16),self.owner,self.session,self.task,selected,tuple(t.strip() for t in terms),topic.strip(),visual,cache_retry)
            return self.proposal
    def reselect_sources(self,owner,exact_proposal):
        """Withdraw only an unsent source preview; retain the approved discovery."""
        self.guard()
        with self.lock:
            self.guard()
            if (owner!=self.owner or exact_proposal is not self.proposal
                    or self.proposal is None or self.confirmed or self.read_attempts):
                raise PermissionError("source_preview_not_withdrawable")
            self.proposal=None
        return self.host_discovery()

    def confirm_sources(self,owner,exact_user_confirmed_proposal):
        with self.lock:
            self.guard()
            if owner!=self.owner or exact_user_confirmed_proposal is not self.proposal or self.proposal is None or self.confirmed:raise PermissionError("separate_exact_source_consent_required")
            self.confirmed=True;self.selected_urls=tuple(x[1] for x in self.proposal.selected)
        steps={}
        for j,entry in enumerate(self.proposal.selected,1):
            steps[f"web.general.read.{j}"]=((),lambda entry=entry:self._read(entry))
        names=tuple(steps)
        steps["web.general.compare"]=(names,lambda *args:self._compare())
        stage=NamesStage(self,steps,'evidence');self.stages.append(stage);return stage
    def _read(self,entry):
        self.guard();i,url,search_sha,q,publisher=entry
        if not self.confirmed or entry not in self.proposal.selected or url in self.read_attempts:raise PermissionError("read_not_approved_or_replay")
        hit=self.hits[i];self.read_attempts[url]="unknown_sent_no_replay"
        p=self.tool.read(self.owner,self.key,hit["provider_opaque"]);self.guard()
        r=p["receipt"];origin=p["origin"]
        if p["url"]!=url or not provenance.valid(r,url,"article") or origin!={"kind":"bing_candidate","query":q,"search_sha256":search_sha,"url":url} or p.get("sources")!=[] or p.get("trust")!="unverified_proxy":raise ValueError("body_origin_or_receipt")
        x=self.tool.passages(self.owner,self.key,p["page_id"],self.proposal.terms);self.guard()
        if x["url"]!=url or x["page_id"]!=p["page_id"] or x["body_sha256"]!=r["digest"] or x.get("sources")!=[] or x.get("trust")!="unverified_proxy":raise ValueError("passage_scope")
        parts=x["passages"]
        if len(parts)>4 or any(not isinstance(z["text"],str) or not 0<len(z["text"])<=600 or digest(z["text"])!=z["sha256"] or not all(t.casefold() in z["text"].casefold() for t in self.proposal.terms) for z in parts):raise ValueError("passage_digest_or_terms")
        visual=None
        if not parts and self.proposal.visual:
            visual=self.tool.observe_visual(self.owner,self.key,p["page_id"],self.proposal.terms,self.guard)
            self.guard()
            if visual["url"]!=url or visual["body_sha256"]!=r["digest"] or visual["sources"]!=[]:
                raise ValueError("visual_observation_binding")
        with self.lock:
            # 只有验证回执后才更新正文状态。
            state="matched_original" if parts else "no_matching_original"
            reason=None if parts else "no_matching_paragraph"
            self.guard()
            self.reads[url]={"url":url,"publisher":publisher,"query":q,"search_sha256":search_sha,"body_sha256":r["digest"],"receipt":deepcopy(r),"passages":deepcopy(parts),"trust":"unverified_proxy",
                             "read_state":state,"read_reason":reason}
            hit.update(read_state=state,read_reason=reason)
            self.read_attempts[url]="complete"
            if visual is not None:self.reads[url]["visual"]=visual
            if not parts and self.proposal.cache_retry:self._retry_page=(url,p["page_id"],r["digest"])
        return {"state":"body_observed","matching_passages":len(parts)}
    def retry_cached_term(self,owner,term):
        # 只用已批准的单页缓存；首次零命中、显式选择、一次消耗，不发新请求。
        self.guard()
        with self.lock:
            if (owner!=self.owner or not self._retry_page or not self.proposal
                    or not self.proposal.cache_retry or self.comparison is None
                    or type(term) is not str or not 1<=len(term.strip())<=60
                    or any(ord(c)<32 for c in term)
                    or term.strip().casefold() in {t.casefold() for t in self.proposal.terms}):
                raise PermissionError("cache_retry_scope")
            url,page_id,body_sha=self._retry_page
            old_term=self.proposal.terms[0]
            observed=self.reads[url]
            if observed["passages"] or observed["body_sha256"]!=body_sha or not provenance.valid(observed["receipt"],url,"article"):
                raise ValueError("cache_retry_prior_observation")
            self._retry_page=None
        self.guard()
        x=self.tool.passages(owner,self.key,page_id,[term.strip()])
        self.guard()
        if (x["url"]!=url or x["page_id"]!=page_id or x["body_sha256"]!=body_sha
                or x["trust"]!="unverified_proxy" or x["sources"]!=[]
                or len(x["passages"])>4 or any(digest(p["text"])!=p["sha256"]
                  or term.strip().casefold() not in p["text"].casefold() for p in x["passages"])):
            raise ValueError("cache_retry_binding")
        return dict(url=url,old_term=old_term,old_passages_count=0,term=term.strip(),
                    body_sha256=body_sha,query=observed["query"],search_sha256=observed["search_sha256"],
                    observed_at=observed["receipt"]["observed_at"],passages=x["passages"],trust="unverified_proxy",sources=[])

    def _compare(self):
        self.guard()
        if set(self.reads)!={x[1] for x in self.proposal.selected}:raise PermissionError("evidence_incomplete")
        records=list(self.reads.values());coverage=[x for x in records if x["passages"]]
        publisher_count=len(set(x["publisher"] for x in coverage));body_count=len(set(x["body_sha256"] for x in coverage))
        # 不把不同页面上的相同正文摘录计作两份不同证据；这仍不是来源独立性证明。
        overlap=False
        if len(coverage)==2:
            a,b=([p["text"] for p in x["passages"]] for x in coverage)
            overlap=any(overlap_keys(a,t) & overlap_keys(b,t) for t in self.proposal.terms)
        status="two_distinct_publisher_observations" if publisher_count>=2 and body_count>=2 and not overlap else "insufficient_distinct_observations"
        self.comparison={"topic":self.proposal.topic,"terms":list(self.proposal.terms),"status":status,"observations":deepcopy(records),"matching_publisher_count":publisher_count,"distinct_body_count":body_count,"overlapping_passage_content":overlap,"publisher_independence_verified":False,"independent_origin_verified":False,"semantic_agreement_evaluated":False,"claim_proven":False,"trust":"unverified_proxy","sources":[]}
        self.guard()
        return {"state":status}
    def host_review(self):
        self.guard()
        with self.lock:
            self.guard()
            if self.comparison is None:raise PermissionError("evidence_incomplete")
            result=deepcopy(self.comparison)
            self.guard()
            return result
    def recovery_offer(self):
        # Host diagnostic only, including after revoke. No automatic replay/mint.
        return {"never_started_queries":[q for q in self.queries if q not in self.attempts],"queries_started_no_automatic_replay":deepcopy(self.attempts),"body_attempts_no_automatic_replay":deepcopy(self.read_attempts),"selected_not_started_need_fresh_discovery":[u for u in self.selected_urls if u not in self.read_attempts],"old_scope_revoked":self.stop.is_set(),"new_confirmation_and_new_observation_required":True,"sources":[]}
    def cancel(self):
        first=not self.stop.is_set();self.stop.set()
        try:
            if first:self.tool.cancel(self.owner,self.key)
        except PermissionError:pass
        finally:
            with self.lock:
                self.hits.clear();self.searches.clear();self.parsed_by_query.clear();self.reads.clear();self.comparison=None;self.proposal=None;self._retry_page=None
                for s in self.stages:s.run.results.clear()
