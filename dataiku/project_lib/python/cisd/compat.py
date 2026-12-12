"""
Library resolution for the target Dataiku code env (Python 3.11, "P311").

That env contains two packages that collide with the libraries this project needs:
  * `fitz==0.0.1.dev2` - an unrelated neuro-imaging package that writes its own `fitz/` module over
    PyMuPDF's legacy `fitz` alias. We therefore import PyMuPDF as `pymupdf` (its real name since 1.24)
    and only fall back to `fitz` when that object really is PyMuPDF.
  * `docx==0.2.4` - a legacy library that installs a `docx.py` module next to python-docx's `docx/`
    package. python-docx wins on import, but we verify it so a broken env fails with a clear message.
"""
import importlib

_PDF = None


def pymupdf():
    """Returns the PyMuPDF module, or None if it is not usable."""
    global _PDF
    if _PDF is not None:
        return _PDF or None
    for name in ("pymupdf", "fitz"):
        try:
            mod = importlib.import_module(name)
        except Exception:  # noqa: BLE001 - a shadowing package may fail in arbitrary ways on import
            continue
        if callable(getattr(mod, "open", None)) and hasattr(mod, "Rect") and hasattr(mod, "Document"):
            _PDF = mod
            return mod
    _PDF = False
    return None


def python_docx():
    """Returns the python-docx module or raises a clear error if a different `docx` shadows it."""
    import docx
    if not hasattr(docx, "Document") or not hasattr(docx, "oxml"):
        raise ImportError("The 'docx' module in this code env is not python-docx (legacy 'docx' package shadows it). "
                          "Install python-docx>=1.1 and remove the legacy 'docx' package.")
    return docx


def environment_report():
    """Versions of the libraries the workbench uses (shown on the Administration page)."""
    import sys
    rep = {"python": sys.version.split()[0]}
    for dist, mod in (("python-docx", "docx"), ("openpyxl", "openpyxl"), ("lxml", "lxml"), ("pandas", "pandas"),
                      ("pdfplumber", "pdfplumber"), ("PyMuPDF", "pymupdf"), ("pillow", "PIL"), ("Flask", "flask")):
        try:
            from importlib.metadata import version
            v = version(dist)
        except Exception:  # noqa: BLE001
            v = None
        ok = True
        try:
            if mod == "docx":
                python_docx()
            elif mod == "pymupdf":
                ok = pymupdf() is not None
            else:
                importlib.import_module(mod)
        except Exception:  # noqa: BLE001
            ok = False
        rep[dist] = {"version": v, "usable": ok}
    return rep
