"""Fix #918: trial-log'taki `[PHASE] <ad> start|end t=+<sn>` isaretlerinden asama basina sure tablosu (salt-okuma).

Veri biclemi: her satir `[PHASE] <ad> start|end t=+<sn>`; t kosunun basindan gecen sure. Ayni ad birden cok kez acilabilir
(servis basina kurulum, yeniden deneme); sure tablosu adin tum acik/kapali araliklarini toplar. Kapanmamis asama `acik`
gosterilir ve toplama katilmaz (son bilinen t'ye kadar da sayilmaz; uydurma sure yazilmaz). Isaret yoksa 'asama verisi yok'.

Kullanim: python -m tools.trials.phases <trial-log-yolu> [--json]
"""
import argparse
import json
import re
import sys
from pathlib import Path
from typing import Optional

PHASE_RE = re.compile(r"^\[PHASE\] (\S+) (start|end) t=\+(\d+(?:\.\d+)?)\s*$")
NO_DATA = "aşama verisi yok"


def parse(text: str) -> list[tuple[str, str, float]]:
    """Metindeki `[PHASE]` satirlari: (ad, start|end, t). Bicimi bozuk satir atlanir."""
    out = []
    for line in text.splitlines():
        m = PHASE_RE.match(line.strip())
        if m:
            out.append((m.group(1), m.group(2), float(m.group(3))))
    return out


def durations(text: str) -> Optional[dict]:
    """Asama tablosu ya da isaret yoksa None. Doner: {"phases": [{name, count, seconds, open}], "total_s", "last_t"}.

    Sira ilk gorulme sirasidir. `end` icin acik `start` yoksa o satir yok sayilir; ayni adin acik baslangici LIFO eslenir."""
    marks = parse(text)
    if not marks:
        return None
    rows: dict[str, dict] = {}
    open_at: dict[str, list[float]] = {}
    for name, kind, t in marks:
        row = rows.setdefault(name, {"name": name, "count": 0, "seconds": 0.0, "open": 0})
        if kind == "start":
            open_at.setdefault(name, []).append(t)
        elif open_at.get(name):
            row["seconds"] += max(0.0, t - open_at[name].pop())
            row["count"] += 1
    for name, starts in open_at.items():
        rows[name]["open"] = len(starts)
    out = []
    for r in rows.values():
        r["seconds"] = round(r["seconds"], 1)
        out.append(r)
    return {"phases": out, "last_t": max(t for _, _, t in marks)}


def phase_table(path) -> Optional[dict]:
    return durations(Path(path).read_text(encoding="utf-8", errors="replace"))


def render(table: Optional[dict]) -> str:
    if table is None:
        return NO_DATA
    rows = [f"{'aşama':<14}{'kez':>5}{'sn':>10}  durum"]
    for r in table["phases"]:
        state = f"açık x{r['open']}" if r["open"] else "kapalı"
        rows.append(f"{r['name']:<14}{r['count']:>5}{r['seconds']:>10.1f}  {state}")
    rows.append(f"son t=+{table['last_t']:.1f} sn")
    return "\n".join(rows)


def record_phase_table(rec: dict, log_dir) -> Optional[dict]:
    """Fix #919: kaydin gunlugunden tablo (`log_path` oncelikli, yoksa eski yol); dosya yoksa None."""
    from tools.trials.classify import record_log_file

    path = record_log_file(rec, log_dir)
    return phase_table(path) if path.is_file() else None


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("log", help="trial-log dosyasi")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    table = phase_table(args.log)
    print(json.dumps(table, ensure_ascii=False) if args.json else render(table))
    return 0


if __name__ == "__main__":
    sys.exit(main())
