"""Fix #806: `streamlit run` hedefi baslatici betikse (Streamlit CLI'ini kendisi cagiriyorsa) actigi uygulama calistirilir.

Imza: benjamin-awd/StatementSensei (fb4b9ee) `entrypoint.py`, `sys.argv = ["streamlit", "run", "webapp/app.py", ...]` kurup
`stcli.main()` cagirir. `streamlit run entrypoint.py` ikinci bir sunucu acmaya calisir: `Runtime instance already exists!`.
Hedef yalniz betikteki sabit metinlerden okunur; depoda var olan ve streamlit iceren TEK .py ise kullanilir.
"""
import ast
import re
from pathlib import Path
from typing import Optional

from backend.services.stack_info import read_text_any

_CLI_IMPORT = re.compile(r"^\s*(?:import\s+streamlit\.(?:web\.)?(?:cli|bootstrap)\b"
                         r"|from\s+streamlit(?:\.web)?\s+import\s+[^\n]*\b(?:cli|bootstrap)\b"
                         r"|from\s+streamlit\.(?:web\.)?(?:cli|bootstrap)\s+import\b)", re.M)
_USES_STREAMLIT = re.compile(r"^\s*(?:import|from)\s+streamlit\b", re.M)


def launched_app(repo_dir: Path, entry: Optional[str]) -> Optional[str]:
    """Baslaticinin actigi betigin depoya gore yolu; `entry` baslatici degilse ya da hedef kesin degilse `entry` aynen doner."""
    if not entry:
        return entry
    repo = repo_dir.resolve()
    script = (repo / entry).resolve()
    try:
        text = read_text_any(script)
        if not _CLI_IMPORT.search(text):
            return entry
        names = {n.value for n in ast.walk(ast.parse(text)) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        found = {path for name in names if name.endswith(".py") and "\n" not in name
                 for path in ((repo / name).resolve(), (script.parent / name).resolve())
                 if path != script and repo in path.parents and path.is_file() and _USES_STREAMLIT.search(read_text_any(path))}
    except (OSError, SyntaxError, ValueError):
        return entry
    return found.pop().relative_to(repo).as_posix() if len(found) == 1 else entry
