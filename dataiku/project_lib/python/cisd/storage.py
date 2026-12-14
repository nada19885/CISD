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


class StorageError(Exception):
    """A storage problem the user can fix (shown as is in the UI)."""


class DataikuFolderStore(BaseStore):
    """Managed folder backed store (dataiku.Folder)."""

    def __init__(self, folder_ref):
        import dataiku  # only available inside DSS
        self.ref = folder_ref
        self.folder = dataiku.Folder(folder_ref)

    def _fail(self, e):
        """Turns 'folder not found' into an actionable message; other errors are raised unchanged."""
        msg = str(e)
        if "not found" in msg.lower() and "folder" in msg.lower():
            try:
                import dataiku
                project = dataiku.default_project_key()
            except Exception:  # noqa: BLE001
                project = "this project"
            raise StorageError(
                f"The managed folder '{self.ref}' does not exist in Dataiku project {project}. Create a managed folder "
                f"named '{self.ref}' in this project (Flow > + Dataset > Folder) and upload the two approved Word "
                f"templates into it, or set SETTINGS['managed_folder'] in config.py to the folder's name or id.") from None
        raise e

    @staticmethod
    def _norm(path):
        return "/" + path.lstrip("/")

    def read_bytes(self, path):
        try:
            with self.folder.get_download_stream(self._norm(path)) as s:
                return s.read()
        except Exception as e:  # noqa: BLE001
            self._fail(e)

    def write_bytes(self, path, data):
        try:
            self.folder.upload_stream(self._norm(path), io.BytesIO(data))
        except Exception as e:  # noqa: BLE001
            self._fail(e)

    def exists(self, path):
        try:
            return self.folder.get_path_details(self._norm(path)).get("exists", False)
        except Exception:  # noqa: BLE001
            return self._norm(path) in set(self._paths())

    def _paths(self):
        try:
            return self.folder.list_paths_in_partition()
        except Exception as e:  # noqa: BLE001
            self._fail(e)

    def list(self, prefix=""):
        p = self._norm(prefix) if prefix else "/"
        return sorted(x.lstrip("/") for x in self._paths() if x.startswith(p))

    def delete(self, path):
        try:
            self.folder.delete_path(self._norm(path))
        except Exception:
            pass


_TEMPLATE_HINTS = {
    "isra": ("information security risk assessment", "information_security_risk_assessment", "isra"),
    "pt": ("penetration", "_pt", "pt_template", "template_pt"),
}


def find_template(kind):
    """Path of the approved template of this kind ('isra' | 'pt'), or None.
    The configured path (templates/TEMPLATE_*.docx) wins; otherwise a .docx at the top level of the storage
    folder whose name matches (e.g. a file dropped there with its original name) is used."""
    from .config import SETTINGS
    store = get_store()
    configured = SETTINGS["isra_template_path" if kind == "isra" else "pt_template_path"]
    if store.exists(configured):
        return configured
    hints = _TEMPLATE_HINTS[kind]
    for p in store.list(""):
        name = p.lstrip("/")
        low = name.lower()
        if low.startswith("assessments/") or "/" in name.strip("/").replace("templates/", "", 1):
            continue
        base = os.path.basename(low)
        if low.endswith(".docx") and not base.startswith("~$") and "template" in base \
                and any(h in base for h in hints):
            return name
    return None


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
