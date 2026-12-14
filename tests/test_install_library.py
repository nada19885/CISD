"""
The one-step installer (tools/install_library.py), run against stand-ins for Dataiku's project library,
managed folder and webapp.

    python tests/test_install_library.py

Covers:
- a fresh install;
- repairing a library where isra/export.py holds the PT code (the "No module named 'cisd.isra.pipeline'" error);
- an inconsistent ZIP that is refused before anything is written;
- unsafe ZIP paths;
- a dry run;
- a second run that changes nothing;
- webapp tabs, backups, and files that are only listed, never deleted.
"""
import io
import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import install_library as I  # noqa: E402

LIB_DIR = os.path.join(ROOT, "dataiku", "project_lib", "python", "cisd")
WEB_DIR = os.path.join(ROOT, "dataiku", "webapp")
FAILS = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def repo_files():
    lib = {}
    for base, _dirs, files in os.walk(LIB_DIR):
        for f in files:
            if f.endswith(".py"):
                p = os.path.join(base, f)
                lib[os.path.relpath(p, LIB_DIR).replace(os.sep, "/")] = open(p, encoding="utf-8").read()
    web = {f: open(os.path.join(WEB_DIR, f), encoding="utf-8").read() for f in I.WEBAPP_TABS.values()}
    return lib, web


LIB, WEB = repo_files()


def make_zip(lib=LIB, web=WEB, root="CISD-main/", extra=None, comment=b"0bdc5e8" + b"a" * 33):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for rel, text in lib.items():
            z.writestr(root + I.LIB_IN_ZIP + rel, text)
        for name, text in web.items():
            z.writestr(root + I.WEB_IN_ZIP + name, text)
        z.writestr(root + "README.md", "readme")
        for name, data in (extra or {}).items():
            z.writestr(name, data)
        z.comment = comment
    return buf.getvalue()


# ---- stand-ins for dataiku.Folder and the dataikuapi project objects -------------------------------------------

class FakeFolder:
    def __init__(self, files=None):
        self.files = {}
        self.clock = 0
        for k, v in (files or {}).items():
            self.put(k, v)

    def put(self, path, data):
        self.clock += 1
        self.files["/" + path.lstrip("/")] = (data, self.clock)

    def list_paths_in_partition(self):
        return sorted(self.files)

    def get_download_stream(self, path):
        return io.BytesIO(self.files[path][0])

    def get_path_details(self, path):
        return {"exists": path in self.files, "lastModified": self.files[path][1]}

    def upload_stream(self, path, f):
        self.put(path, f.read())


class Item:
    def __init__(self, store, name, parent, folder):
        self.store, self.name, self.parent = store, name, parent
        self.children = set() if folder else None

    @property
    def path(self):
        return "/" if self.parent is None else (self.parent.path.rstrip("/") + "/" + self.name)

    def list(self):
        return sorted(self.children, key=lambda x: x.name)

    def get_child(self, name):
        return next((c for c in self.children if c.name == name), None)

    def add_folder(self, name):
        self.store.folders.add(self.path.rstrip("/") + "/" + name)
        c = Item(self.store, name, self, True)
        self.children.add(c)
        return c

    def add_file(self, name):
        p = self.path.rstrip("/") + "/" + name
        assert p not in self.store.data, "add_file on an existing file"
        self.store.data[p] = ""
        c = Item(self.store, name, self, False)
        self.children.add(c)
        return c

    def read(self):
        return self.store.data[self.path]

    def write(self, data):
        assert isinstance(data, bytes), "the installer sends bytes (str bodies are not UTF-8 safe on DSS 14)"
        if self.store.fail_on and self.path.endswith(self.store.fail_on):
            raise RuntimeError("HTTP 500")
        self.store.data[self.path] = data.decode("utf-8")
        self.store.writes.append(self.path)


class LibraryStore:
    def __init__(self, data):
        self.data = dict(data)
        self.folders = set()
        self.writes = []
        self.fail_on = None

    def library(self):
        root = Item(self, "/", None, True)
        paths = set(self.folders)
        for p in self.data:
            parts = p.strip("/").split("/")
            paths.update("/" + "/".join(parts[:i]) for i in range(1, len(parts)))
        for p in sorted(paths, key=lambda x: x.count("/")):
            parent = self._find(root, p.rsplit("/", 1)[0] or "/")
            if parent.get_child(p.rsplit("/", 1)[1]) is None:
                parent.children.add(Item(self, p.rsplit("/", 1)[1], parent, True))
        for p in self.data:
            parent = self._find(root, p.rsplit("/", 1)[0])
            parent.children.add(Item(self, p.rsplit("/", 1)[1], parent, False))
        return FakeLibrary(root, self)

    def _find(self, root, path):
        node = root
        for part in [x for x in path.split("/") if x]:
            node = node.get_child(part) if node is not None and node.children is not None else None
        return node


class FakeLibrary:
    def __init__(self, root, store):
        self.root, self.store = root, store

    def get_file(self, path):
        n = self.store._find(self.root, path)
        return n if n is not None and n.children is None else None

    def get_folder(self, path):
        n = self.store._find(self.root, path)
        return n if n is not None and n.children is not None else None


class Obj:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class FakeWebapp:
    def __init__(self, wid, name, params):
        self.id, self.name = wid, name
        self.raw = {"id": wid, "name": name, "type": "STANDARD", "params": dict(params)}
        self.restarts = 0
        self.saves = 0

    def get_settings(self):
        import copy
        raw = copy.deepcopy(self.raw)
        app = self

        class Settings:
            def get_raw(self):
                return raw

            def save(self):
                app.raw = copy.deepcopy(raw)
                app.saves += 1
        return Settings()

    def start_or_restart_backend(self):
        self.restarts += 1
        return Obj(wait_for_result=lambda: None)

    def get_state(self):
        return Obj(running=True)


class FakeProject:
    def __init__(self, store, webapps):
        self.store, self.webapps = store, {w.id: w for w in webapps}

    def get_library(self):
        return self.store.library()

    def list_webapps(self):
        return [Obj(id=w.id, name=w.name) for w in self.webapps.values()]

    def get_webapp(self, wid):
        return self.webapps[wid]


def cisd_webapp(wid="aB3dE9x", **overrides):
    params = {"python": "from cisd import edits, service, storage, tools\n# old", "html": "<div>old</div>",
              "css": "body{}", "js": "// old", "backendEnabled": True}
    params.update(overrides)
    return FakeWebapp(wid, "CISD portal", params)


def lib_paths(lib):
    return {f"/{I.LIB_TARGET}/{k}": v for k, v in lib.items()}


def run(folder, project, **kw):
    lines = []
    try:
        result = I.install(folder=folder, project=project, out=lines.append, **kw)
        return result, "\n".join(lines), None
    except I.InstallError as e:
        return None, "\n".join(lines), str(e)


# ---- tests ------------------------------------------------------------------------------------------------

print("== the repository's library passes the installer's own checks")
check(I.check_library(LIB) == [], "no import problems in the repository library")

print("== fresh install into an empty library")
folder = FakeFolder({"CISD-main.zip": make_zip()})
store = LibraryStore({"/python/README.txt": "x"})
app = cisd_webapp()
other = FakeWebapp("Zz1", "Another app", {"python": "import pandas", "html": "", "css": "", "js": ""})
proj = FakeProject(store, [other, app])
res, out, err = run(folder, proj)
check(err is None, "installs without error" + (f" ({err})" if err else ""))
check(all(store.data.get(f"/python/cisd/{k}") == v for k, v in LIB.items()), "all 23 library files written with the repository content")
check("commit 0bdc5e8" in out and "Read-back check: all" in out, "reports the commit and the read-back check")
check(app.raw["params"]["js"] == WEB["app.js"] and app.raw["params"]["python"] == WEB["backend.py"]
      and app.raw["params"]["html"] == WEB["body.html"] and app.raw["params"]["css"] == WEB["style.css"],
      "the CISD webapp's four tabs now hold the repository files")
check(app.raw["params"]["backendEnabled"] is True, "other webapp settings are kept")
check(other.saves == 0 and other.restarts == 0, "a webapp that does not run cisd is left alone")
check(app.restarts == 1 and "Backend restarted: running" in out, "the backend is restarted once")
backups = [p for p in folder.files if p.startswith("/_install_backups/")]
app_js = next((p for p in backups if p.endswith("/webapp/app.js")), None)
check(app_js is not None and folder.files[app_js][0] == b"// old",
      "the replaced webapp tabs are backed up in the managed folder")

print("== second run: nothing to change")
store.writes.clear()
res, out, err = run(folder, proj)
check(err is None and res["library"] == [] and res["webapp"] == [], "nothing planned")
check(store.writes == [] and app.restarts == 1, "nothing written and no restart")
check("Nothing changed, so the backend was not restarted" in out, "says so")

print("== repairing the reported error: isra/export.py holds the PT export code, llm.py is old")
broken = lib_paths(LIB)
broken["/python/cisd/isra/export.py"] = LIB["pt/export.py"]
broken["/python/cisd/llm.py"] = LIB["llm.py"].replace("_loads_lenient(", "json.loads(")
broken["/python/cisd/old_helper.py"] = "x = 1\n"
broken["/python/cisd/isra/__pycache__/x.py"] = "junk"
store = LibraryStore(broken)
app = cisd_webapp(python=WEB["backend.py"], html=WEB["body.html"], css=WEB["style.css"], js=WEB["app.js"])
folder = FakeFolder({"CISD-main.zip": make_zip()})
res, out, err = run(folder, FakeProject(store, [app]))
check(err is None, "installs without error" + (f" ({err})" if err else ""))
check(sorted(r for r, _, _ in res["library"]) == ["isra/export.py", "llm.py"], "only the two wrong files are rewritten")
check(store.data["/python/cisd/isra/export.py"] == LIB["isra/export.py"], "isra/export.py now holds the ISRA export code")
check("updated  isra/export.py" in out and "lines)" in out, "the report shows each updated file with its line counts")
check("not in the ZIP (left as is): old_helper.py" in out and "/python/cisd/old_helper.py" in store.data,
      "a file that is not in the ZIP is listed and kept")
check("__pycache__" not in out, "__pycache__ is ignored")
bk = {p: d for p, (d, _) in folder.files.items() if p.startswith("/_install_backups/")}
check(any(p.endswith("/library/python/cisd/isra/export.py") and d.decode() == LIB["pt/export.py"] for p, d in bk.items()),
      "the wrong isra/export.py is backed up before it is replaced")
check(res["webapp"] == [] and app.saves == 0, "webapp tabs already up to date are not saved again")
check(app.restarts == 1, "the backend is restarted because the library changed")

print("== a ZIP whose library is inconsistent is refused before anything is written")
bad_lib = dict(LIB)
bad_lib["isra/export.py"] = LIB["pt/export.py"]
store = LibraryStore(lib_paths(LIB))
app = cisd_webapp()
folder = FakeFolder({"CISD-main.zip": make_zip(lib=bad_lib)})
res, out, err = run(folder, FakeProject(store, [app]))
check(err is not None and "isra/export.py line 17: imports cisd.isra.pipeline, which does not exist" in err,
      "names the file, the line and the missing module")
check(store.writes == [] and app.saves == 0 and app.restarts == 0, "nothing written, nothing restarted")
syntax = dict(LIB)
syntax["util.py"] = LIB["util.py"] + "\ndef broken(:\n"
res, out, err = run(FakeFolder({"c.zip": make_zip(lib=syntax)}), FakeProject(LibraryStore({}), []))
check(err is not None and "util.py line" in err and "not valid Python" in err, "a syntax error is refused")
missing = {k: v for k, v in LIB.items() if k != "pt/export.py"}
res, out, err = run(FakeFolder({"c.zip": make_zip(lib=missing)}), FakeProject(LibraryStore({}), []))
check(err is not None and "pt/export.py is missing" in err, "a ZIP without a required file is refused")

print("== unsafe paths and wrong ZIPs")
folder = FakeFolder({"evil.zip": make_zip(extra={"CISD-main/" + I.LIB_IN_ZIP + "../../../evil.py": "x=1"})})
store = LibraryStore({})
res, out, err = run(folder, FakeProject(store, []))
check(err is not None and "unsafe path" in err and store.writes == [], "a path with .. is refused")
folder = FakeFolder({"other.zip": b"PK not a zip", "photos.zip": make_zip(lib={}, web={}),
                     "assessments/a1/upload.zip": make_zip()})
res, out, err = run(folder, FakeProject(LibraryStore({}), []))
check(err is not None and "Download ZIP" in err, "no usable ZIP: explains how to get one")
res, out, err = run(FakeFolder({"a.zip": make_zip()}), FakeProject(LibraryStore({}), []), zip_name="CISD-main.zip")
check(err is not None and "ZIP files there: a.zip" in err, "a ZIP_NAME that is not there lists the ZIPs present")


class MissingFolder(FakeFolder):
    def list_paths_in_partition(self):
        raise RuntimeError("Managed folder name not found: cisd_workbench in CISD_3")


res, out, err = run(MissingFolder(), FakeProject(LibraryStore({}), []))
check(err is not None and "Cannot open the managed folder 'cisd_workbench'" in err, "a missing managed folder is explained")

print("== newest ZIP wins; a ZIP of the folder itself (no top folder) also works")
old_lib = dict(LIB)
old_lib["util.py"] = LIB["util.py"] + "\n# older\n"
folder = FakeFolder({"CISD-old.zip": make_zip(lib=old_lib), "CISD-main.zip": make_zip(root="", comment=b"")})
store = LibraryStore({})
res, out, err = run(folder, FakeProject(store, []))
check(err is None and "CISD-main.zip" in out and "Several ZIPs" in out, "uses the newest ZIP and says so")
check(store.data["/python/cisd/util.py"] == LIB["util.py"], "the newest ZIP's content is installed")
check("No webapp in this project runs the CISD backend yet" in out and "Restart the webapp backend" in out,
      "without a CISD webapp it says so and asks for a manual restart")

print("== dry run, ambiguous webapps, unexpected webapp settings, a failed write")
store = LibraryStore(lib_paths(old_lib))
app = cisd_webapp()
res, out, err = run(FakeFolder({"z.zip": make_zip()}), FakeProject(store, [app]), dry_run=True)
check(err is None and res["dry_run"] and [r for r, _, _ in res["library"]] == ["util.py"] and len(res["webapp"]) == 4,
      "the dry run lists the planned changes")
check(store.writes == [] and app.saves == 0 and app.restarts == 0 and "DRY_RUN: nothing was changed" in out,
      "and changes nothing")
store = LibraryStore({})
res, out, err = run(FakeFolder({"z.zip": make_zip()}), FakeProject(store, [cisd_webapp("w1"), cisd_webapp("w2")]))
check(err is not None and "Set WEBAPP_ID" in err and store.writes == [], "two CISD webapps: asks for WEBAPP_ID before writing")
res, out, err = run(FakeFolder({"z.zip": make_zip()}), FakeProject(LibraryStore({}), [cisd_webapp("w1"), cisd_webapp("w2")]),
                    webapp_id="w2")
check(err is None, "WEBAPP_ID chooses one")
odd = FakeWebapp("w3", "odd", {"backend": "from cisd import service", "page": "x"})
store = LibraryStore({})
res, out, err = run(FakeFolder({"z.zip": make_zip()}), FakeProject(store, [odd]))
check(err is None and "not updated: the webapp settings have no python, html, css, js entry" in out and odd.saves == 0,
      "unexpected webapp settings: the tabs are left alone and it says so")
check(len(store.data) == len(LIB) and odd.restarts == 1, "the library is still installed and the backend restarted")
store = LibraryStore({})
store.fail_on = "/pipelines.py"
res, out, err = run(FakeFolder({"z.zip": make_zip()}), FakeProject(store, [cisd_webapp()]))
check(err is not None and "Writing pipelines.py failed" in err and "run the installer again" in err, "a failed write says how far it got")
store.fail_on = None
res, out, err = run(FakeFolder({"z.zip": make_zip()}), FakeProject(store, [cisd_webapp()]))
check(err is None and all(store.data.get(f"/python/cisd/{k}") == v for k, v in LIB.items()), "running again finishes the install")

print("\nALL PASSED" if not FAILS else f"\n{len(FAILS)} FAILED")
sys.exit(1 if FAILS else 0)
