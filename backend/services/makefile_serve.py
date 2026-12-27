"""Fix #546: Makefile'in `serve` hedefi sitenin yerel sunucusunu tarif ediyorsa komutlar oradan alinir.

abrahamalen/alen-abraham.github.io: `serve: build` -> `uv run ... python site/build.py`, sonra
`python3 -m http.server $(PORT) -d public`; baska proje dosyasi yok. `make` calistirilmaz: satirlar acilir, yalniz
kabuk ozelligi kullanmayan ve bilinen araclarla baslayan komutlar kabul edilir ve risk kapisindan gecirilir.
"""
import re
import shutil
from pathlib import Path
from typing import NamedTuple, Optional

from backend.services import command_risk
from backend.services.stack_info import read_text_any

_TARGETS = ("serve", "dev", "run", "start", "preview")
_TOOLS = {"python", "python3", "uv"}
_SERVES = re.compile(r"\bhttp\.server\b|\buvicorn\b|\bflask\b.*\brun\b|\bstreamlit\s+run\b|\brunserver\b|\bmkdocs\s+serve\b")
_SHELL = re.compile(r"[|;&<>`$(){}\\]")
_VARIABLE = re.compile(r"^([A-Za-z_]\w*)\s*(?:\?|:|::)?=\s*(.*)$")
_RULE = re.compile(r"^([A-Za-z_][\w.-]*)\s*:(?!=)\s*([^#]*)")
_PORT_NAMES = ("PORT", "HTTP_PORT", "SERVE_PORT", "DEV_PORT")


class MakeServe(NamedTuple):
    target: str
    build: Optional[str]
    run: str


def _parse(text: str) -> tuple[dict[str, str], dict[str, tuple[list[str], list[str]]]]:
    """({degisken: deger}, {hedef: (onkosullar, komut satirlari)})."""
    variables: dict[str, str] = {}
    rules: dict[str, tuple[list[str], list[str]]] = {}
    current: Optional[str] = None
    for line in text.replace("\r\n", "\n").replace("\\\n", " ").split("\n"):
        if line.startswith("\t"):
            if current and line.strip() and not line.strip().startswith("#"):
                rules[current][1].append(line.strip().lstrip("@-+"))
            continue
        variable, rule = _VARIABLE.match(line), _RULE.match(line)
        if variable:
            variables[variable.group(1)] = variable.group(2).strip()
        elif rule:
            current = rule.group(1)
            rules.setdefault(current, ([], []))[0].extend(rule.group(2).split())
        elif line.strip() and not line.startswith("#"):
            current = None
    return variables, rules


def _expand(command: str, variables: dict[str, str]) -> str:
    for _ in range(5):
        expanded = re.sub(r"\$[({](\w+)[)}]", lambda m: variables.get(m.group(1), m.group(0)), command)
        if expanded == command:
            break
        command = expanded
    return " ".join(command.split())


def _acceptable(command: str) -> bool:
    tool = command.split()[0] if command.split() else ""
    return (tool in _TOOLS and not _SHELL.search(command) and not command_risk.assess([command])
            and (tool != "uv" or bool(shutil.which("uv"))))


def makefile_serve(repo_dir: Path, port: int) -> Optional[MakeServe]:
    path = next((repo_dir / n for n in ("Makefile", "makefile", "GNUmakefile") if (repo_dir / n).is_file()), None)
    if path is None:
        return None
    variables, rules = _parse(read_text_any(path)[:200_000])
    used_port = next((n for n in _PORT_NAMES if n in variables), None)
    values = {**variables, **({used_port: str(port)} if used_port else {})}
    for target in _TARGETS:
        prerequisites, recipe = rules.get(target, ([], []))
        steps = [c for p in prerequisites for c in rules.get(p, ([], []))[1]]
        if len(recipe) != 1 or len(steps) > 1 or any(rules.get(p, ([], []))[0] for p in prerequisites):
            continue
        run = _expand(recipe[0], values)
        run = re.sub(r"(\bhttp\.server\s+)\d{2,5}\b", rf"\g<1>{port}", run)
        build = _expand(steps[0], values) if steps else None
        if _SERVES.search(run) and str(port) in run.split() and all(_acceptable(c) for c in (run, build) if c):
            return MakeServe(target, build, re.sub(r"^python3\b", "python", run))
    return None
