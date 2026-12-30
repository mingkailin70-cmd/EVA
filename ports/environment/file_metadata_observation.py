"""Host-only metadata observation of one registered file, no content read."""
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import threading
import time
from local_projects import h
from project_files import Close, Refused, approved_root, identity, info, open_checked

def stamp(handle):
    i = info(handle)
    return (i.highSize << 32 | i.lowSize, i.write.dwHighDateTime << 32 | i.write.dwLowDateTime)

class FileMetadataObservation:
    """Baseline is metadata at enrollment, not the registered content hash."""
    def __init__(self, store, owner, session, task, project, generation, file_id,
                 sha256, watch_id, current, seconds=60):
        if (not all(type(x) is str and 1 <= len(x) <= 128 for x in
                    (owner, session, task, project, generation, watch_id))
                or not isinstance(file_id, str) or not re.fullmatch(r"[0-9a-f]{24}", file_id)
                or not isinstance(sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", sha256)
                or not callable(current) or type(seconds) is not int or not 1 <= seconds <= 60):
            raise ValueError("invalid_file_scope")
        self.store, self.current = store, current
        self.binding = (owner, session, task, project, generation, file_id, sha256, watch_id)
        self.until = time.monotonic() + seconds
        self.lock = threading.RLock()
        self.closed = False
        self.used = False
        self.root_handle = self.handle = None
        try:
            with store.lock:
                self._guard()
                key, gen, catalog = store.source_catalog(owner)
                if key != project or gen != generation or not any(
                    x["fileId"] == file_id and x["sha256"] == sha256 for x in catalog["files"]
                ):
                    raise PermissionError("file_scope_changed")
                with closing(store.connect(True)) as db:
                    row = store._row(db, owner, project)
                    if row["gen"] != generation:
                        raise PermissionError("file_scope_changed")
                    manifest = json.loads(row["manifest"])
                    choices = [(name, inst) for name, inst, sha in manifest["files"]
                               if h(project + "\x00" + name)[:24] == file_id and sha == sha256]
                    if len(choices) != 1:
                        raise PermissionError("file_scope_changed")
                    name, self.instance = choices[0]
                    if Path(name).name != name or ":" in name or name in ("", ".", ".."):
                        raise Refused("invalid_registered_filename")
                    self.root = approved_root(row["root"])
                    self.root_instance = manifest["root_instance"]
                    self.path = self.root / name
                self._guard()
                self.root_handle = open_checked(self.root, True)
                if identity(self.root_handle) != self.root_instance:
                    raise Refused("root_identity_changed")
                self._guard()
                self.handle = open_checked(self.path, metadata_only=True)
                if identity(self.handle) != self.instance:
                    raise Refused("file_identity_changed")
                self.baseline = stamp(self.handle)
                self._guard()
        except BaseException:
            self.close()
            raise

    def _guard(self):
        owner, _, _, project, gen, *_ = self.binding
        try:
            active = self.current(*self.binding) is True and self.store.current(owner, project, gen)
        except Exception:
            active = False
        if self.closed or not active or time.monotonic() >= self.until:
            self.close()
            raise PermissionError("file_scope_expired")

    def observe(self, send_one):
        """One trusted host delivery, under store lock and current grant."""
        with self.lock, self.store.lock:
            # RLock permits callbacks to reenter. Consume before any callback.
            if self.used:
                raise PermissionError("file_observation_used")
            self.used = True
            try:
                self._guard()
                status = "unavailable"
                root_now = file_now = None
                try:
                    root_now = open_checked(approved_root(self.root), True)
                    if identity(root_now) != self.root_instance:
                        status = "source_changed"
                    else:
                        self._guard()
                        file_now = open_checked(self.path, metadata_only=True)
                        if identity(file_now) != self.instance:
                            status = "source_changed"
                        else:
                            # 只比较属性，不证明正文一致。
                            now = stamp(file_now)
                            if now == stamp(self.handle):
                                status = "unchanged" if now == self.baseline else "metadata_changed"
                except (Refused, OSError):
                    status = "unavailable"
                finally:
                    if file_now is not None: Close(file_now)
                    if root_now is not None: Close(root_now)
                self._guard()
                return send_one(dict(status=status, watch_id=self.binding[-1],
                                     source_revision=self.binding[4],
                                     observed_at=datetime.now(timezone.utc).isoformat(),
                                     observation="file_metadata_only"))
            finally:
                self.close()

    def close(self):
        with self.lock:
            self.closed = True
            for attr in ("handle", "root_handle"):
                handle = getattr(self, attr)
                if handle is not None:
                    Close(handle)
                    setattr(self, attr, None)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
