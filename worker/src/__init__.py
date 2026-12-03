import os
from pathlib import Path

backend_root = Path(os.getenv("CKPA_BACKEND_ROOT", Path(__file__).resolve().parents[2] / "backend"))
backend_src = backend_root / "src"
if backend_src.is_dir() and str(backend_src) not in __path__:
    __path__.append(str(backend_src))