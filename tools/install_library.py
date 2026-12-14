"""
Installs or updates the CISD code on Dataiku in one step, from the repository ZIP, with no copy-paste.

How to use it
1. On GitHub, open the repository and choose  Code > Download ZIP  (you get CISD-main.zip).
2. In the Dataiku project, open the managed folder  cisd_workbench  and upload that ZIP (drag and drop).
3. Open a Python notebook in the project (Notebooks > + New notebook > Python), paste this whole file into
   a cell and run it.  Keep the notebook: next time, upload the new ZIP and run the cell again.

What it does
- It takes the newest ZIP in the managed folder that contains the CISD code.
- It checks the ZIP before changing anything:
  - every library file must be valid Python;
  - every import between the CISD modules must point at a module and a name that exist.
- It writes each changed file of  python/cisd  into the project library, creating missing folders and files.
  Then it reads every file back, to confirm that Dataiku now holds exactly the repository version.
- It updates the webapp's Python, HTML, CSS and JS tabs.  The webapp is the one whose backend imports cisd.
- It keeps the replaced versions in the managed folder, under  _install_backups/<date-time>/ .
- It restarts the webapp backend, but only if something changed.
  A restart stops any analysis that is running at that moment.

It never deletes anything.  Library files that are not in the ZIP are listed only.
It reads and writes only this Dataiku project and its managed folder, and sends nothing anywhere else.
Set DRY_RUN = True to see what would change without changing anything.
"""
import ast
import datetime
import difflib
import hashlib
import io
import time
import zipfile

# ---- settings -------------------------------------------------------------------------------------------
FOLDER = "cisd_workbench"   # the managed folder that holds the ZIP
ZIP_NAME = None             # None: the newest ZIP there that contains the CISD code.  Or a name, e.g. "CISD-main.zip"
UPDATE_WEBAPP = True        # also replace the webapp's Python / HTML / CSS / JS tabs
WEBAPP_ID = None            # None: the webapp whose backend imports cisd.  Or its id (the short code in its URL)
RESTART_BACKEND = True      # restart the webapp backend when something changed
DRY_RUN = False             # True: only show what would change
# ----------------------------------------------------------------------------------------------------------

LIB_IN_ZIP = "dataiku/project_lib/python/cisd/"
WEB_IN_ZIP = "dataiku/webapp/"
LIB_TARGET = "python/cisd"
WEBAPP_TABS = {"python": "backend.py", "html": "body.html", "css": "style.css", "js": "app.js"}
BACKUP_ROOT = "_install_backups"
MAX_FILE_BYTES = 2_000_000
REQUIRED = ("__init__.py", "config.py", "service.py", "isra/export.py", "pt/export.py")

NO_ZIP_HELP = (
    "No ZIP with the CISD code was found in the managed folder '{folder}'.\n"
    "On GitHub choose Code > Download ZIP, upload the ZIP to the managed folder '{folder}', and run this again.")


class InstallError(Exception):
    pass


def _norm(text):
    """Same rule as verify_library.py: line endings and trailing spaces do not count."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(line.rstrip() for line in text.split("\n")).rstrip("\n")


def _fingerprint(text):
    return hashlib.sha256(_norm(text).encode("utf-8")).hexdigest()[:16]


def _changed_lines(old, new):
    plus = minus = 0
    for line in difflib.unified_diff(_norm(old).split("\n"), _norm(new).split("\n"), lineterm="", n=0):
        if line.startswith("+") and not line.startswith("+++"):
            plus += 1
        elif line.startswith("-") and not line.startswith("---"):
            minus += 1
    return f"+{plus} / -{minus} lines"


# ---- reading the ZIP --------------------------------------------------------------------------------------

def _open_zip(folder, path):
    try:
        with folder.get_download_stream(path) as s:
            return zipfile.ZipFile(io.BytesIO(s.read()))
    except zipfile.BadZipFile:
        return None


def _find_root(z):
    """Where the repository starts inside the ZIP: 'CISD-main/' for a GitHub download, '' for a ZIP of the folder."""
    marker = LIB_IN_ZIP + "__init__.py"
    roots = {n[: -len(marker)] for n in z.namelist() if n.endswith(marker)}
    roots = {r for r in roots if r == "" or r.endswith("/")}
    return roots.pop() if len(roots) == 1 else None


def _modified(folder, path):
    try:
        return folder.get_path_details(path).get("lastModified") or 0
    except Exception:  # noqa: BLE001
        return 0


def _pick_zip(folder, folder_name, zip_name, out):
    try:
        listing = folder.list_paths_in_partition()
    except Exception as e:  # noqa: BLE001
        raise InstallError(f"Cannot open the managed folder '{folder_name}' ({e}). "
                           f"Create it in this project, or set FOLDER to its name.") from None
    paths = [p for p in listing
             if p.lower().endswith(".zip") and not p.lstrip("/").startswith((BACKUP_ROOT + "/", "assessments/"))]
    if zip_name:
        want = "/" + zip_name.lstrip("/")
        if want not in paths:
            names = ", ".join(p.lstrip("/") for p in paths) or "none"
            raise InstallError(f"'{zip_name}' is not in the managed folder '{folder_name}'. ZIP files there: {names}.")
        paths = [want]
    found = []
    for p in paths:
        z = _open_zip(folder, p)
        root = _find_root(z) if z is not None else None
        if root is not None:
            found.append((_modified(folder, p), p, z, root))
    if not found:
        raise InstallError(NO_ZIP_HELP.format(folder=folder_name))
    found.sort(key=lambda x: (x[0], x[1]))
    _, path, z, root = found[-1]
    if len(found) > 1:
        out("Several ZIPs contain the CISD code; using the newest one. Set ZIP_NAME to choose another.")
    return path.lstrip("/"), z, root


def _text(z, info):
    if info.file_size > MAX_FILE_BYTES:
        raise InstallError(f"{info.filename} is too large ({info.file_size} bytes) to be a CISD source file.")
    try:
        return z.read(info).decode("utf-8")
    except UnicodeDecodeError:
        raise InstallError(f"{info.filename} is not UTF-8 text.") from None


def _load(z, root):
    """The library files {'isra/export.py': text} and the webapp files {'app.js': text} found in the ZIP."""
    lib, web = {}, {}
    for info in z.infolist():
        name = info.filename
        if info.is_dir() or not name.startswith(root):
            continue
        rel = name[len(root):]
        if rel.startswith(LIB_IN_ZIP):
            sub = rel[len(LIB_IN_ZIP):]
            parts = sub.split("/")
            if "\\" in sub or any(p in ("", ".", "..") or p.startswith(".") for p in parts):
                raise InstallError(f"Refusing a ZIP entry with an unsafe path: {name}")
            if sub.endswith(".py") and "__pycache__" not in parts:
                lib[sub] = _text(z, info)
        elif rel.startswith(WEB_IN_ZIP) and rel[len(WEB_IN_ZIP):] in WEBAPP_TABS.values():
            web[rel[len(WEB_IN_ZIP):]] = _text(z, info)
    return lib, web


def _commit(z):
    c = (z.comment or b"").decode("ascii", "replace").strip()
    return c[:7] if len(c) == 40 and all(ch in "0123456789abcdef" for ch in c) else None


# ---- checking the code before installing it -------------------------------------------------------------------

def _top_level_names(tree):
    names = set()

    def visit(body):
        for n in body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(n.name)
            elif isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                for t in (n.targets if isinstance(n, ast.Assign) else [n.target]):
                    names.update(x.id for x in ast.walk(t) if isinstance(x, ast.Name))
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                for a in n.names:
                    names.add(a.asname or a.name.split(".")[0])
            else:
                for field in ("body", "orelse", "finalbody"):
                    if isinstance(getattr(n, field, None), list):
                        visit(getattr(n, field))
                for h in getattr(n, "handlers", None) or []:
                    visit(h.body)
    visit(tree.body)
    return names


def check_library(lib):
    """Problems that would break the backend at import time: [] when the code is consistent."""
    problems = [f"{need} is missing" for need in REQUIRED if need not in lib]
    modules = {}
    for rel in lib:
        parts = ["cisd"] + rel[:-3].split("/")
        modules[".".join(parts[:-1] if parts[-1] == "__init__" else parts)] = rel
    trees = {}
    for rel, src in sorted(lib.items()):
        try:
            trees[rel] = ast.parse(src, filename=rel)
        except SyntaxError as e:
            problems.append(f"{rel} line {e.lineno}: not valid Python ({e.msg})")
    defined = {m: _top_level_names(trees[r]) for m, r in modules.items() if r in trees}
    for rel, tree in sorted(trees.items()):
        package = ["cisd"] + rel.split("/")[:-1]
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    if a.name.split(".")[0] == "cisd" and a.name not in modules:
                        problems.append(f"{rel} line {node.lineno}: imports {a.name}, which does not exist")
                continue
            if not isinstance(node, ast.ImportFrom):
                continue
            if node.level:
                if node.level > len(package):
                    problems.append(f"{rel} line {node.lineno}: relative import goes above the cisd package")
                    continue
                base = package[: len(package) - node.level + 1]
                target = ".".join(base + (node.module.split(".") if node.module else []))
            elif node.module and node.module.split(".")[0] == "cisd":
                target = node.module
            else:
                continue
            if target not in modules:
                problems.append(f"{rel} line {node.lineno}: imports {target}, which does not exist")
                continue
            names = defined.get(target)
            if names is None or "__getattr__" in names:
                continue
            for a in node.names:
                if a.name != "*" and a.name not in names and f"{target}.{a.name}" not in modules:
                    problems.append(f"{rel} line {node.lineno}: imports {a.name} from {target}, "
                                    f"which does not define it")
    return problems


# ---- the project library ----------------------------------------------------------------------------------

def _library_files(library):
    """{'isra/export.py': handle} for the .py files now under python/cisd."""
    out = {}
    top = library.get_folder("/" + LIB_TARGET)

    def walk(folder, prefix):
        for item in folder.list():
            if item.children is None:
                if item.name.endswith(".py"):
                    out[prefix + item.name] = item
            elif item.name != "__pycache__":
                walk(item, prefix + item.name + "/")
    if top is not None:
        walk(top, "")
    return out


def _ensure_folder(library, path):
    folder = library.get_folder("/")
    for part in path.split("/"):
        child = folder.get_child(part)
        if child is None:
            child = folder.add_folder(part)
        elif child.children is None:
            raise InstallError(f"The library has a file where a folder is expected: {child.path}")
        folder = child
    return folder


def _write_library_file(library, rel, text):
    data = text.encode("utf-8")
    f = library.get_file(f"/{LIB_TARGET}/{rel}")
    if f is None:
        folder = _ensure_folder(library, "/".join([LIB_TARGET] + rel.split("/")[:-1]))
        f = folder.add_file(rel.split("/")[-1])
    f.write(data)


# ---- the webapp -----------------------------------------------------------------------------------------

def _is_cisd_webapp(raw):
    params = raw.get("params") or {}
    return any(isinstance(v, str) and "from cisd import" in v for v in params.values())


def _find_webapp(project, webapp_id):
    if webapp_id:
        webapp = project.get_webapp(webapp_id)
        return webapp, webapp.get_settings()
    found = []
    for item in project.list_webapps():
        webapp = project.get_webapp(item.id)
        try:
            settings = webapp.get_settings()
        except Exception:  # noqa: BLE001
            continue
        if _is_cisd_webapp(settings.get_raw()):
            found.append((item, webapp, settings))
    if not found:
        return None, None
    if len(found) > 1:
        listed = ", ".join(f"'{i.name}' (id {i.id})" for i, _, _ in found)
        raise InstallError(f"Several webapps run the CISD backend: {listed}. Set WEBAPP_ID to the one to update.")
    return found[0][1], found[0][2]


def _restart(webapp, out, wait_seconds=60):
    try:
        future = webapp.start_or_restart_backend()
        try:
            future.wait_for_result()
        except Exception:  # noqa: BLE001  (some versions return no job to wait for)
            pass
    except Exception as e:  # noqa: BLE001
        out(f"Could not restart the backend ({e}). Restart it by hand in the webapp.")
        return False
    deadline = time.time() + wait_seconds
    while True:
        try:
            if webapp.get_state().running:
                out("Backend restarted: running.")
                return True
        except Exception:  # noqa: BLE001
            pass
        if time.time() >= deadline:
            out("Backend restart requested, but it is not running yet. If it does not start, open the webapp's "
                "Log tab: the error is there.")
            return False
        time.sleep(2)


# ---- main -----------------------------------------------------------------------------------------------

def install(zip_name=ZIP_NAME, update_webapp=UPDATE_WEBAPP, webapp_id=WEBAPP_ID, restart_backend=RESTART_BACKEND,
            dry_run=DRY_RUN, folder_name=FOLDER, folder=None, project=None, out=print):
    if folder is None or project is None:
        import dataiku
        folder = folder if folder is not None else dataiku.Folder(folder_name)
        project = project if project is not None else dataiku.api_client().get_default_project()

    # 1. read and check everything first; nothing is written if a check fails
    zip_path, z, root = _pick_zip(folder, folder_name, zip_name, out)
    lib, web = _load(z, root)
    commit = _commit(z)
    out(f"ZIP: {folder_name}/{zip_path}" + (f" (commit {commit})" if commit else ""))
    problems = check_library(lib)
    if problems:
        raise InstallError("The ZIP's library is not consistent, so nothing was installed:\n  - "
                           + "\n  - ".join(problems))
    out(f"Checks passed: {len(lib)} library files, imports consistent.")

    webapp = settings = None
    if update_webapp or restart_backend:
        webapp, settings = _find_webapp(project, webapp_id)
        if webapp is None:
            out("No webapp in this project runs the CISD backend yet: its tabs are not updated and it is not "
                "restarted. (Set WEBAPP_ID to choose one.)")

    tab_changes, tab_problem = [], None
    if update_webapp and settings is not None:
        params = settings.get_raw().get("params") or {}
        missing = [t for t in WEBAPP_TABS if not isinstance(params.get(t), str)]
        missing_files = [f for f in WEBAPP_TABS.values() if f not in web]
        if missing or missing_files:
            tab_problem = ("the webapp settings have no " + ", ".join(missing) + " entry" if missing
                           else "the ZIP has no " + ", ".join(missing_files))
        else:
            tab_changes = [t for t in WEBAPP_TABS if _fingerprint(params[t]) != _fingerprint(web[WEBAPP_TABS[t]])]

    library = project.get_library()
    current = _library_files(library)
    plan = []
    for rel in sorted(lib):
        handle = current.get(rel)
        if handle is None:
            plan.append((rel, "created", None))
        else:
            old = handle.read()
            if _fingerprint(old) != _fingerprint(lib[rel]):
                plan.append((rel, "updated", old))
    extra = sorted(set(current) - set(lib))

    # 2. report the plan
    out(f"\nLibrary {LIB_TARGET}:")
    for rel, action, old in plan:
        out(f"  {action:<8} {rel}" + (f"   ({_changed_lines(old, lib[rel])})" if old is not None else ""))
    out(f"  {len(lib) - len(plan)} files already up to date")
    for rel in extra:
        out(f"  not in the ZIP (left as is): {rel}")
    if settings is not None and update_webapp:
        name = settings.get_raw().get("name") or ""
        out(f"\nWebapp '{name}':")
        if tab_problem:
            out(f"  not updated: {tab_problem}. Paste the webapp files by hand.")
        for t in tab_changes:
            out(f"  updated  {t.upper() if t != 'python' else 'Python'} tab "
                f"({WEBAPP_TABS[t]}, {_changed_lines(settings.get_raw()['params'][t], web[WEBAPP_TABS[t]])})")
        if not tab_problem:
            out(f"  {len(WEBAPP_TABS) - len(tab_changes)} tabs already up to date")
    if dry_run:
        out("\nDRY_RUN: nothing was changed.")
        return {"library": plan, "webapp": tab_changes, "extra": extra, "dry_run": True}

    # 3. back up what will be replaced, then write
    stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    backups = 0
    for rel, action, old in plan:
        if old is not None:
            folder.upload_stream(f"{BACKUP_ROOT}/{stamp}/library/{LIB_TARGET}/{rel}", io.BytesIO(old.encode("utf-8")))
            backups += 1
    if tab_changes:
        params = settings.get_raw()["params"]
        for t in tab_changes:
            folder.upload_stream(f"{BACKUP_ROOT}/{stamp}/webapp/{WEBAPP_TABS[t]}",
                                 io.BytesIO(params[t].encode("utf-8")))
            backups += 1
    if backups:
        out(f"\nReplaced versions saved in {folder_name}/{BACKUP_ROOT}/{stamp}/")

    for n, (rel, _action, _old) in enumerate(plan, 1):
        try:
            _write_library_file(library, rel, lib[rel])
        except Exception as e:
            raise InstallError(f"Writing {rel} failed ({e}). {n - 1} of {len(plan)} files were written; "
                               f"run the installer again to finish.") from e
    if tab_changes:
        params = settings.get_raw()["params"]
        for t in tab_changes:
            params[t] = web[WEBAPP_TABS[t]]
        settings.save()

    # 4. read everything back from Dataiku
    after = _library_files(project.get_library())
    wrong = [rel for rel in sorted(lib) if rel not in after or _fingerprint(after[rel].read()) != _fingerprint(lib[rel])]
    if wrong:
        raise InstallError("After writing, these library files still differ from the ZIP: " + ", ".join(wrong)
                           + ". Run the installer again; if it repeats, check your write access to the library.")
    out(f"Read-back check: all {len(lib)} library files on Dataiku match the ZIP.")

    restarted = False
    if restart_backend and webapp is not None:
        if plan or tab_changes:
            restarted = _restart(webapp, out)
        else:
            out("Nothing changed, so the backend was not restarted.")
    elif plan or tab_changes:
        out("Restart the webapp backend so that it loads the new code.")
    out("Done.")
    return {"library": plan, "webapp": tab_changes, "extra": extra, "dry_run": False, "restarted": restarted}


if __name__ == "__main__":
    try:
        install()
    except InstallError as err:
        print("\nNOT INSTALLED: " + str(err))
