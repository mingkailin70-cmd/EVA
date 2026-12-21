"""One-shot host/browser handoff. DOM-only results are never citations."""
from time import monotonic
from p3_web import Hit, normalize_query

class BrowserDiscovery:
    def __init__(self, observed_query, hits, *, seen_at, ttl=90):
        self._query = normalize_query(observed_query)
        self._hits = tuple(hits[:12])
        self._expires = seen_at + min(90, max(0, ttl))
        self._used = False

    def search(self, query, *, request_id, deadline):
        if self._used or not self._query or query != self._query or monotonic() >= min(deadline, self._expires):
            return []
        self._used = True
        return [Hit(title, url) for title, url in self._hits]

    def read(self, url, *, query, request_id, deadline):
        # Browser DOM without verified transport is only a discovery result.
        return None

