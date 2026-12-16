"""results.jsonl'den ozet rapor (Markdown) uretir: kapsam, basari orani, ekosistem ve hata dagilimi.

Hata siniflari her raporda gunluk kuyrugundan yeniden hesaplanir; classify.py'ye yeni sinif eklenince eski
kayitlar da yeni siniflarla sayilir. "Son durum" tablolari her reponun en son denemesini kullanir;
"ilk deneme" sutunu ayni repolarin orneklemden ilk alindigi sonucu gosterir (once/sonra karsilastirmasi).

Kullanim: uv run python -m tools.trials.report [--out docs/trial-runs/REPORT.md]
"""
import argparse
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.trials.classify import classify_log  # noqa: E402
from tools.trials.loop import stage_of  # noqa: E402

DATA = ROOT / "docs" / "trial-runs"


def load(path: Path) -> list[dict]:
    recs = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        rec["repo"] = rec["repo"].lstrip("\ufeff")  # 2026-12-17 00:16 BOM'lu kuyruk satiri (duzeltildi)
        recs.append(rec)
    for r in recs:
        if r.get("verdict") == "fail" and r.get("log_tail") is not None:
            r["stage"] = stage_of(r.get("statuses") or [], bool(r.get("timed_out")), r["log_tail"])
            cls = classify_log(r["log_tail"], r.get("stage"))
            if r.get("timed_out") and cls in ("install_other", "start_other", "no_health_response"):
                cls = f"timeout_{r.get('stage')}"
            r["class"] = cls
    return recs


def latest(recs: Iterable[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in recs:
        out[r["repo"].lower()] = r
    return out


def first(recs: Iterable[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in recs:
        out.setdefault(r["repo"].lower(), r)
    return out


def pct(a: int, b: int) -> str:
    return f"{100 * a / b:.1f}%" if b else "-"


def summary(recs: list[dict]) -> dict:
    last = latest(recs)
    v = Counter(r["verdict"] for r in last.values())
    tried = v["success"] + v["fail"]
    return {"repos": len(last), "verdicts": v, "tried": tried, "success": v["success"],
            "rate": pct(v["success"], tried)}


def table(head: list[str], rows: list[list]) -> str:
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    lines += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


def by_key(last: dict[str, dict], key: str) -> list[list]:
    groups: dict[str, Counter] = defaultdict(Counter)
    for r in last.values():
        groups[str(r.get(key) or "-")][r["verdict"]] += 1
    rows = []
    for k, c in sorted(groups.items(), key=lambda kv: -sum(kv[1].values())):
        tried = c["success"] + c["fail"]
        rows.append([k, sum(c.values()), c["out_of_scope"], c["unknown"], tried, c["success"],
                     pct(c["success"], tried)])
    return rows


def render(recs: list[dict]) -> str:
    last = latest(recs)
    init = first(r for r in recs if r.get("source") == "sample")
    s = summary(recs)
    v = s["verdicts"]
    init_ok = sum(1 for r in init.values() if r["verdict"] == "success")
    init_tried = sum(1 for r in init.values() if r["verdict"] in ("success", "fail"))
    fails = [r for r in last.values() if r["verdict"] == "fail"]
    run_times = sorted(r["run_s"] for r in last.values() if r.get("run_s"))
    times = [r["at"] for r in recs if r.get("at")]
    span = (f"{datetime.fromtimestamp(min(times)):%Y-%m-%d %H:%M} – {datetime.fromtimestamp(max(times)):%Y-%m-%d %H:%M}"
            if times else "-")
    parts = [
        "# Deneme döngüsü raporu",
        f"Üretildi: {datetime.now():%Y-%m-%d %H:%M}. Kayıt aralığı: {span}. Toplam deneme kaydı: {len(recs)}.",
        "## Genel",
        table(["Ölçü", "Değer"], [
            ["Farklı repo", s["repos"]],
            ["Kapsam dışı (algılayıcı)", v["out_of_scope"]],
            ["Belirsiz (çalıştırma komutu bulunamadı)", v["unknown"]],
            ["Algılama/klon hatası", v["error"]],
            ["Kapsam içi, çalıştırıldı", s["tried"]],
            ["Başarılı (sağlık kontrolü geçti)", s["success"]],
            ["Başarı oranı (son durum)", s["rate"]],
            ["Başarı oranı (ilk deneme)", f"{pct(init_ok, init_tried)} ({init_ok}/{init_tried})"],
            ["Medyan çalıştırma süresi (sn)", run_times[len(run_times) // 2] if run_times else "-"],
        ]),
        "## Ekosisteme göre (son durum)",
        table(["Ekosistem", "Repo", "Kapsam dışı", "Belirsiz", "Çalıştırıldı", "Başarılı", "Oran"],
              by_key(last, "ecosystem")),
        "## Algılanan framework'e göre (son durum)",
        table(["Framework", "Repo", "Kapsam dışı", "Belirsiz", "Çalıştırıldı", "Başarılı", "Oran"],
              by_key(last, "framework")),
        "## Yıldız aralığına göre",
        table(["Yıldız", "Repo", "Kapsam dışı", "Belirsiz", "Çalıştırıldı", "Başarılı", "Oran"],
              by_key(last, "stars_bin")),
        "## Başarısızlık sınıfları (son durum)",
        table(["Sınıf", "Repo", "Aşama dağılımı", "Örnekler"], [
            [cls, n, ", ".join(f"{k}:{c}" for k, c in Counter(r.get("stage") for r in fails if r["class"] == cls).items()),
             ", ".join([r["repo"] for r in fails if r["class"] == cls][:4])]
            for cls, n in Counter(r["class"] for r in fails).most_common()
        ]),
        "## Kapsam dışı nedenleri",
        table(["Sınıf", "Repo"], [[k, n] for k, n in Counter(
            r.get("framework") for r in last.values() if r["verdict"] == "out_of_scope").most_common()]),
        "## Commit'e göre başarı (o commit'le alınan denemeler)",
        table(["Commit", "Çalıştırıldı", "Başarılı", "Oran"], commit_rows(recs)),
    ]
    return "\n\n".join(parts) + "\n"


def commit_rows(recs: list[dict]) -> list[list]:
    order: list[str] = []
    c: dict[str, Counter] = defaultdict(Counter)
    for r in recs:
        if r["commit"] not in c:
            order.append(r["commit"])
        c[r["commit"]][r["verdict"]] += 1
    return [[k, c[k]["success"] + c[k]["fail"], c[k]["success"], pct(c[k]["success"], c[k]["success"] + c[k]["fail"])]
            for k in order]


def main(argv: Optional[list[str]] = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", type=Path, default=DATA / "results.jsonl")
    ap.add_argument("--out", type=Path, default=None)
    a = ap.parse_args(argv)
    text = render(load(a.results))
    if a.out:
        a.out.write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
