"""Fix #557/#558: README'deki sarmalayici betik giris olur; README'deki tek arayuz yolu bulunur."""
import pytest

from backend.services.detector import StackDetector
from backend.services.documented_entry import page_paths

README = "```bash\nset -a; . ./.env; set +a\n.venv/bin/python strumenti/avvia.py\n```\nScout: `http://localhost:8710/scout`.\n"
SCRIPT = '''import uvicorn
from app.web import app

app.mount("/scout", object())

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8710)
'''
FILES = {"requirements.txt": "fastapi\nuvicorn\n", "app/__init__.py": "", "README.md": README,
         "app/web.py": "from fastapi import FastAPI\napp = FastAPI()\n", "strumenti/avvia.py": SCRIPT}


def _analyze(tmp_path, **changes):
    for rel, text in {**FILES, **changes}.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return StackDetector().analyze(tmp_path, port=8301)


def test_documented_wrapper_is_the_entry(tmp_path):  # therealpan/scout
    info = _analyze(tmp_path)
    assert info.run_command == "python strumenti/avvia.py" and info.port == 8710
    assert [(s["run_command"], s["port"]) for s in info.services] == [("python strumenti/avvia.py", 8710)]


@pytest.mark.parametrize("script", ["from app.web import app\nprint(app)\n",
                                    "import uvicorn\nfrom app.other import app\nuvicorn.run(app, port=1234)\n"])
def test_other_scripts_do_not_replace_uvicorn(tmp_path, script):
    assert "uvicorn app.web:app" in _analyze(tmp_path, **{"strumenti/avvia.py": script}).run_command


@pytest.mark.parametrize("text,paths", [
    ("Open http://localhost:8710/scout.", ["/scout"]),
    ("http://localhost:8000/admin/ and http://localhost:8000/docs", ["/admin"]),
    ("http://localhost:8000/ or http://localhost:8000/admin", []),
    ("http://localhost:8000/a and http://localhost:8000/b", ["/a", "/b"]),
    ("http://localhost:8000/api/v1/items http://localhost:8000/health", []),
])
def test_documented_pages(tmp_path, text, paths):
    (tmp_path / "README.md").write_text(text, encoding="utf-8")
    assert page_paths(tmp_path) == paths
