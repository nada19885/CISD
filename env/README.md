# Code environment

`dataiku_p311_requirements.txt` is the exact package list of the Dataiku **P311** code env (Python 3.11, 331 packages).
Entries that were installed from local wheels (`name @ file:///...`) were converted to `name==version`.
`workbench_minimal_requirements.txt` is only what this project imports (12 packages) - enough to run it.

## Create a new Dataiku code env with the same libraries

1. *Administration → Code envs → New Python env*. Name it e.g. `cisd_p311`, **Python 3.11**, "Install mandatory
   packages" on (needed for notebooks/webapps).
2. *Packages to install → Requested packages (pip)*: paste the content of `dataiku_p311_requirements.txt`
   (use the "Update" button afterwards).
3. Heads-up:
   * The list includes `torch`, CUDA, `docling`, `gradio`, `streamlit`... several GB. If you only need this workbench,
     paste `workbench_minimal_requirements.txt` instead.
   * `fitz==0.0.1.dev2` is not on the public PyPI mirror I could reach; your Dataiku server's own index has it.
     It is an unrelated package that shadows PyMuPDF's `fitz` module - the workbench imports `pymupdf` instead.
   * With strict dependency resolution `pdfplumber==0.11.10` asks for `pillow>=12.2` while the list pins
     `pillow==11.3.0` (that is how the original env is). If the install stops on this conflict, install the list with
     `pip install --no-deps -r dataiku_p311_requirements.txt` from a shell on the Dataiku server (the list is a complete
     freeze, so no dependency is missing), then attach that env in Dataiku as an existing/"non-managed path" env.
4. Select the env on the webapp (*Settings → Python backend → Code env*).

## Verify an environment against the list

```bash
python env/check_env.py                       # compares against the full list
python env/check_env.py env/workbench_minimal_requirements.txt
```

In a Dataiku notebook that uses the code env: `%run env/check_env.py`. It prints missing packages, different versions
and extra packages (exit code 1 if something is missing or different).
