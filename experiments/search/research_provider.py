"""Compose discovery and body readers supplied by the authorized local host."""
from browser_provider import BrowserProvider

class ResearchProvider(BrowserProvider):
    def __init__(self, observe, *, verified_body=None):
        super().__init__(observe)
        self._verified_body = verified_body

    def read(self, url, *, query, request_id, deadline):
        # No direct network fallback. run_web checks the returned receipt.
        if self._verified_body is None:
            return None
        return self._verified_body(url, query=query, request_id=request_id, deadline=deadline)

