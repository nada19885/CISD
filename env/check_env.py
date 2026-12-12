"""
Compares the running Python environment with a frozen requirements file.

    python env/check_env.py [env/dataiku_p311_requirements.txt]

Run it with the interpreter of the code env you want to verify (e.g. in a Dataiku notebook:
%run env/check_env.py). Prints missing packages, version differences and extra packages.
"""
import re
import sys
from importlib.metadata import distributions

path = sys.argv[1] if len(sys.argv) > 1 else __file__.replace("check_env.py", "dataiku_p311_requirements.txt")


def norm(n):
    return re.sub(r"[-_.]+", "-", n).lower()


want = {}
for line in open(path):
    line = line.split("#")[0].strip()
    m = re.match(r"^([A-Za-z0-9_.\-]+)==(\S+)$", line)
    if m:
        want[norm(m.group(1))] = (m.group(1), m.group(2))
have = {norm(d.metadata["Name"]): d.version for d in distributions() if d.metadata["Name"]}

missing = sorted(n for n in want if n not in have)
differ = sorted((n, want[n][1], have[n]) for n in want if n in have and have[n] != want[n][1])
extra = sorted(n for n in have if n not in want)
print(f"python {sys.version.split()[0]}   wanted {len(want)}   installed {len(have)}")
print(f"\nMISSING ({len(missing)}):", ", ".join(want[n][0] + "==" + want[n][1] for n in missing) or "none")
print(f"\nDIFFERENT VERSION ({len(differ)}):")
for n, w, h in differ:
    print(f"  {n}: wanted {w}, installed {h}")
print(f"\nEXTRA, not in the list ({len(extra)}):", ", ".join(extra[:40]) + (" ..." if len(extra) > 40 else "") if extra else "\nEXTRA: none")
sys.exit(1 if (missing or differ) else 0)
