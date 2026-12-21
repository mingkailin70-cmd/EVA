"""Bounded CPU-only retrieval over the active records in one authorized snapshot."""
import hashlib, logging, os, sys, threading, time
from pathlib import Path

ROOT=Path(os.environ.get('EVA_ENGINE_ASSETS',Path(__file__).resolve().parent))
ASSETS=ROOT/'models/bge-small-zh-v1.5'
LOCK=threading.Lock()
_engine=None
_cache={}
_retry_after=0
status='idle'
DIGESTS={'model_quantized.onnx':'15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc',
         'tokenizer.json':'48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26'}


class Encoder:
    def __init__(self):
        for name,h in DIGESTS.items():
            if hashlib.sha256((ASSETS/name).read_bytes()).hexdigest()!=h:
                raise ValueError('encoder checksum mismatch')
        deps=str(ROOT/'runtime/memory-deps')
        if deps not in sys.path:
            sys.path.append(deps)
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer
        self.np=np
        self.tok=Tokenizer.from_file(str(ASSETS/'tokenizer.json'))
        self.tok.enable_truncation(max_length=256)
        self.tok.enable_padding(pad_id=self.tok.token_to_id('[PAD]'))
        cfg=ort.SessionOptions()
        cfg.intra_op_num_threads=3
        cfg.inter_op_num_threads=1
        cfg.add_session_config_entry('session.intra_op.allow_spinning','0')
        self.model=ort.InferenceSession(str(ASSETS/'model_quantized.onnx'),cfg,providers=['CPUExecutionProvider'])

    def encode(self,texts):
        np=self.np
        batch=self.tok.encode_batch(texts)
        inputs={key:np.asarray([getattr(x,field) for x in batch],dtype=np.int64)
                for key,field in [('input_ids','ids'),('attention_mask','attention_mask'),('token_type_ids','type_ids')]}
        vectors=self.model.run(['last_hidden_state'],inputs)[0][:,0,:].copy()
        lengths=np.linalg.norm(vectors,axis=1,keepdims=True)
        if not np.isfinite(lengths).all() or (lengths<1e-8).any():
            raise ValueError('invalid embedding')
        return vectors/lengths


def scores(question,rows):
    global _engine,_cache,_retry_after,status
    if not rows or time.monotonic()<_retry_after:
        return {}
    with LOCK:
        try:
            if _engine is None:
                _engine=Encoder()
            current={hashlib.sha256(r['content'].encode()).digest():r['content'] for r in rows[:256]}
            _cache={k:v for k,v in _cache.items() if k in current}
            missing=[k for k in current if k not in _cache]
            for i in range(0,len(missing),12):
                keys=missing[i:i+12]
                _cache.update(zip(keys,_engine.encode([current[k] for k in keys])))
            q=_engine.encode(['为这个句子生成表示以用于检索相关文章：'+question])[0]
            status='ready'
            return {r['id']:float(_cache[hashlib.sha256(r['content'].encode()).digest()] @ q)
                    for r in rows[:256]}
        except Exception as e:
            status='lexical'
            _cache.clear()
            _retry_after=time.monotonic()+60
            logging.warning('Using local keyword fallback (%s)',type(e).__name__)
            return {}
