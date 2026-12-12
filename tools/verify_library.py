"""
Checks that the project library on the Dataiku server matches this repository.

Use: open a Python notebook in the Dataiku project (any code env that has the project library),
paste this whole file into a cell and run it.  (Or  %run verify_library.py  if it is uploaded.)
It lists every file of python/cisd as OK / OUTDATED / MISSING / EXTRA.  It reads files only.
"""
import hashlib
import os

# BEGIN MANIFEST
MANIFEST = {
    "__init__.py": "e3b0c44298fc1c14",
    "compat.py": "48057ba7a6ee9e37",
    "config.py": "7d36937b06eb45bd",
    "docx_engine.py": "14cdfa97660d722c",
    "edits.py": "19097c96c916ca44",
    "facts.py": "d53cc1568a22087e",
    "ingest.py": "b9dbe038e8c8eee9",
    "isra/__init__.py": "e3b0c44298fc1c14",
    "isra/answers.py": "60f7319b96a5e712",
    "isra/catalogue.py": "cd507a6800634ddd",
    "isra/export.py": "d3c120eb14a55c43",
    "isra/risk.py": "f8f6cb160641d997",
    "isra/rules.py": "7134c89436012c56",
    "llm.py": "d019df70a7a2fe8f",
    "pipelines.py": "ccddde20412bacb4",
    "pt/__init__.py": "e3b0c44298fc1c14",
    "pt/export.py": "6f948f4c302e9d65",
    "pt/pipeline.py": "5463a3f5323fbaca",
    "service.py": "c24d85cc196573f1",
    "storage.py": "d15fe8089e96831b",
    "tools.py": "7346d264fed9abd1",
    "util.py": "4ea557816e8b8606",
}
# END MANIFEST


def _norm_hash(data):
    text = data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    text = "\n".join(line.rstrip() for line in text.split("\n")).rstrip("\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def verify(lib_dir=None):
    if lib_dir is None:
        import cisd
        lib_dir = os.path.dirname(cisd.__file__)
    print("library folder:", lib_dir)
    bad = 0
    for rel, want in sorted(MANIFEST.items()):
        p = os.path.join(lib_dir, *rel.split("/"))
        if not os.path.exists(p):
            print(f"  MISSING   {rel}")
            bad += 1
            continue
        data = open(p, "rb").read()
        if _norm_hash(data) == want:
            print(f"  ok        {rel}")
        else:
            print(f"  OUTDATED  {rel}   ({len(data.splitlines())} lines on the server - replace with the repository version)")
            bad += 1
    for base, _d, files in os.walk(lib_dir):
        for f in files:
            if f.endswith(".py"):
                rel = os.path.relpath(os.path.join(base, f), lib_dir).replace(os.sep, "/")
                if rel not in MANIFEST:
                    print(f"  EXTRA     {rel}   (not part of the repository; harmless unless it shadows a module)")
    print("\nRESULT:", "library matches the repository" if not bad else f"{bad} file(s) to fix")
    return bad == 0


if __name__ == "__main__":
    verify()
