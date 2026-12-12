"""
Regenerates the file fingerprints embedded in tools/verify_library.py.
Run it before committing any change under dataiku/project_lib:   python tools/make_manifest.py
"""
import hashlib
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(ROOT, "dataiku", "project_lib", "python", "cisd")
VERIFY = os.path.join(ROOT, "tools", "verify_library.py")


def norm_hash(data):
    text = data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    text = "\n".join(line.rstrip() for line in text.split("\n")).rstrip("\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


entries = {}
for base, _dirs, files in os.walk(LIB):
    for f in sorted(files):
        if f.endswith(".py"):
            p = os.path.join(base, f)
            entries[os.path.relpath(p, LIB).replace(os.sep, "/")] = norm_hash(open(p, "rb").read())
block = "MANIFEST = {\n" + "".join(f'    "{k}": "{v}",\n' for k, v in sorted(entries.items())) + "}\n"
src = open(VERIFY).read()
src = re.sub(r"# BEGIN MANIFEST\n.*?# END MANIFEST", lambda m: "# BEGIN MANIFEST\n" + block + "# END MANIFEST", src, flags=re.S)
open(VERIFY, "w").write(src)
print(f"{len(entries)} files fingerprinted")
