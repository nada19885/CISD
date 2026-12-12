"""
Storage abstraction.

Production: a Dataiku managed folder (works with any Dataiku storage connection:
filesystem, S3, Azure Blob, HDFS ...). Local development: a directory.

Layout inside the folder
    templates/TEMPLATE_ISRA.docx, templates/TEMPLATE_PT.docx
    catalogue/pt_catalogue.json                       (versioned reusable PT guidance)
    assessments/<aid>/state.json                      (current structured assessment)
    assessments/<aid>/audit.jsonl                     (append-only audit events)
    assessments/<aid>/docs/<doc_id>/<filename>        (original uploads, untouched)
    assessments/<aid>/assets/<asset_id>.<ext>         (preserved images)
    assessments/<aid>/snapshots/rev_<n>.json          (frozen revisions used for export)
    assessments/<aid>/exports/<report_id>.docx
"""
import io
import json
import os
import threading


class BaseStore:
    def read_bytes(self, path):
        raise NotImplementedError

    def write_bytes(self, path, data):
        raise NotImplementedError

    def exists(self, path):
        raise NotImplementedError

    def list(self, prefix=""):
        raise NotImplementedError

    def delete(self, path):
        raise NotImplementedError

    # helpers -------------------------------------------------------------
    def read_json(self, path, default=None):
        if not self.exists(path):
            return default
        return json.loads(self.read_bytes(path).decode("utf-8"))

    def write_json(self, path, obj):
        self.write_bytes(path, json.dumps(obj, ensure_ascii=False, indent=1, default=str).encode("utf-8"))

    def append_line(self, path, obj):
        line = (json.dumps(obj, ensure_ascii=False, default=str) + "\n").encode("utf-8")
        old = self.read_bytes(path) if self.exists(path) else b""
        self.write_bytes(path, old + line)

    def read_lines(self, path):
        if not self.exists(path):
            return []
        return [json.loads(l) for l in self.read_bytes(path).decode("utf-8").splitlines() if l.strip()]


class LocalStore(BaseStore):
    def __init__(self, root):
        self.root = os.path.abspath(root)
        os.makedirs(self.root, exist_ok=True)

    def _p(self, path):
        full = os.path.abspath(os.path.join(self.root, path.lstrip("/")))
        if not full.startswith(self.root):
            raise ValueError("path escapes storage root")
        return full

    def read_bytes(self, path):
        with open(self._p(path), "rb") as f:
            return f.read()

    def write_bytes(self, path, data):
        full = self._p(path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        tmp = full + ".tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, full)

    def exists(self, path):
        return os.path.exists(self._p(path))

    def list(self, prefix=""):
        base = self._p(prefix) if prefix else self.root
        out = []
        if not os.path.exists(base):
            return out
        for dp, _, files in os.walk(base):
            for fn in files:
                rel = os.path.relpath(os.path.join(dp, fn), self.root).replace(os.sep, "/")
                out.append(rel)
        return sorted(out)

    def delete(self, path):
        if self.exists(path):
            os.remove(self._p(path))


class DataikuFolderStore(BaseStore):
    """Managed folder backed store (dataiku.Folder)."""

    def __init__(self, folder_ref):
        import dataiku  # only available inside DSS
        self.folder = dataiku.Folder(folder_ref)

    @staticmethod
    def _norm(path):
        return "/" + path.lstrip("/")

    def read_bytes(self, path):
        with self.folder.get_download_stream(self._norm(path)) as s:
            return s.read()

    def write_bytes(self, path, data):
        self.folder.upload_stream(self._norm(path), io.BytesIO(data))

    def exists(self, path):
        try:
            return self.folder.get_path_details(self._norm(path)).get("exists", False)
        except Exception:
            return self._norm(path) in set(self.folder.list_paths_in_partition())

    def list(self, prefix=""):
        p = self._norm(prefix) if prefix else "/"
        return sorted(x.lstrip("/") for x in self.folder.list_paths_in_partition() if x.startswith(p))

    def delete(self, path):
        try:
            self.folder.delete_path(self._norm(path))
        except Exception:
            pass


_STORE = None
_STORE_LOCK = threading.Lock()
_ASSESSMENT_LOCKS = {}


def get_store():
    """Returns the process-wide store. CISD_LOCAL_STORE env var selects local mode."""
    global _STORE
    with _STORE_LOCK:
        if _STORE is None:
            local = os.environ.get("CISD_LOCAL_STORE")
            if local:
                _STORE = LocalStore(local)
            else:
                from .config import SETTINGS
                _STORE = DataikuFolderStore(SETTINGS["managed_folder"])
        return _STORE


def set_store(store):
    global _STORE
    _STORE = store


def assessment_lock(aid):
    with _STORE_LOCK:
        if aid not in _ASSESSMENT_LOCKS:
            _ASSESSMENT_LOCKS[aid] = threading.RLock()
        return _ASSESSMENT_LOCKS[aid]
