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
    "config.py": "b028e2a466d8ca47",
    "docx_engine.py": "14cdfa97660d722c",
    "edits.py": "db2531da9bd0fc9a",
    "facts.py": "c26730d08e0f76b7",
    "ingest.py": "b9dbe038e8c8eee9",
    "isra/__init__.py": "e3b0c44298fc1c14",
    "isra/answers.py": "6c35664eaa762428",
    "isra/catalogue.py": "cd507a6800634ddd",
    "isra/export.py": "d3c120eb14a55c43",
    "isra/risk.py": "1efd3360f9231ff5",
    "isra/rules.py": "7134c89436012c56",
    "llm.py": "7ecff57e52b8f272",
    "pipelines.py": "8127eb4e38e2023b",
    "pt/__init__.py": "e3b0c44298fc1c14",
    "pt/export.py": "6f948f4c302e9d65",
    "pt/pipeline.py": "577924728172bb30",
    "service.py": "ddfe615c62a4fb17",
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
