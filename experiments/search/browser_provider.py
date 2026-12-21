"""Host-only discovery receipts. Result pages alone cannot establish citations."""
from dataclasses import dataclass
from time import monotonic
from p3_web import Hit

@dataclass(frozen=True)
class SearchObservation:
    query: str
    request_id: str
    observed_at: float
    hits: tuple[Hit, ...]

class BrowserProvider:
    def __init__(self, observe):
        self._observe=observe

    def search(self, query, *, request_id, deadline):
        if monotonic() >= deadline:
            return []
        started=monotonic()
        x=self._observe(query, request_id=request_id, deadline=deadline)
        now=monotonic()
        if (type(x) is not SearchObservation or x.query != query or x.request_id != request_id
                or not started <= x.observed_at <= now < deadline or type(x.hits) is not tuple):
            return []
        return list(x.hits[:12])

    def read(self, url, *, query, request_id, deadline):
        return None

