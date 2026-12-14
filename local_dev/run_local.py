"""
Local development server for the CISD Workbench (no Dataiku needed).

    python local_dev/run_local.py [--port 8100] [--store ./.local_store] [--user analyst1] [--real-llm]

* Storage: a local folder instead of the `cisd_workbench` managed folder.
* LLM: the deterministic mock (local_dev/mock_llm.py). It only extracts `KEY: value` lines, so it is meant
  for UI / workflow testing, not for judging output quality. Never point this at real bank documents.
* Identity: CISD_LOCAL_USER, overridable per request with the X-Local-User header (to test access control).
* The page is assembled the same way Dataiku does it: body.html with style.css and app.js inlined.
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "dataiku", "project_lib", "python"))
sys.path.insert(0, os.path.join(ROOT, "dataiku", "webapp"))
sys.path.insert(0, HERE)


def create_app(store_dir, user="analyst1", mock=True):
    os.environ["CISD_LOCAL_STORE"] = store_dir
    os.environ.setdefault("CISD_LOCAL_USER", user)
    from cisd import llm, storage
    from cisd.config import SETTINGS
    storage.set_store(storage.LocalStore(store_dir))
    if mock:
        from mock_llm import mock_complete, mock_vision
        llm.set_backend(mock_complete)
        llm.set_vision_backend(mock_vision)
    store = storage.get_store()
    for kind, path in (("ISRA", SETTINGS["isra_template_path"]), ("PT", SETTINGS["pt_template_path"])):
        src = os.path.join(HERE, f"TEMPLATE_{kind}.docx")
        if not store.exists(path):
            if not os.path.exists(src):
                print(f"[run_local] {src} not found - copy the approved {kind} template there (it is not in the "
                      "repository) or upload it on the Administration page; exports fail until then.")
                continue
            with open(src, "rb") as fh:
                store.write_bytes(path, fh.read())

    import backend  # registers the routes on backend.app
    app = backend.app
    web = os.path.join(ROOT, "dataiku", "webapp")

    @app.route("/")
    def index():
        def rd(n):
            with open(os.path.join(web, n), encoding="utf-8") as fh:
                return fh.read()
        return ("<!DOCTYPE html><html><head><meta charset='utf-8'><title>CISD Workbench (local)</title><style>" +
                rd("style.css") + "</style></head><body>" + rd("body.html") + "<script>" + rd("app.js") +
                "</script></body></html>")
    return app


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8100)
    ap.add_argument("--store", default=os.path.join(ROOT, ".local_store"))
    ap.add_argument("--user", default="analyst1")
    ap.add_argument("--real-llm", action="store_true", help="use the Dataiku LLM Mesh (only inside DSS)")
    a = ap.parse_args()
    create_app(os.path.abspath(a.store), a.user, mock=not a.real_llm).run(host="127.0.0.1", port=a.port, threaded=True)
