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

from backend.api.routes import CONTAINER_HEALTH_TIMEOUT_S  # noqa: E402  (tek kaynak, Fix #926)
from tools.trials.classify import classify_log, record_log_file  # noqa: E402
from tools.trials.loop import counted_superclass, stage_of  # noqa: E402

DATA = ROOT / "docs" / "trial-runs"

# Fix #876: statik site cercevelerinin TEK listesi (final_framework degerleri). Detector'da statik cikti ureten baska
# cerceve yok (grep: yalniz static_html); jekyll/hugo Docker ile sunulur ama icerik olarak statik sitedir.
STATIC_FRAMEWORKS = ("static_html", "jekyll_docker", "hugo_docker")

# Fix #876: kaydin harness_note metninde bu parcalar varsa kaynak sonradan kapatilmis/silinmistir (kucuk harf, ascii).
CLOSED_NOTE_MARKERS = ("erisime kapatilmis", "kapatilmis kaynak", "silinmis kaynak", "depo silinmis")


def _read_raw(path: Path) -> list[dict]:
    raw = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        rec["repo"] = rec["repo"].lstrip("\ufeff")  # 2026-12-17 00:16 BOM'lu kuyruk satiri (duzeltildi)
        raw.append(rec)
    return raw


def _ascii_lower(text: str) -> str:
    return text.translate(str.maketrans("ıİşŞğĞüÜöÖçÇ", "iisSgGuUoOcC")).lower()


def closed_sources(raw: list[dict], recs: Optional[list[dict]] = None) -> list[str]:
    """Kaynagi kapatilmis/silinmis repolar (Fix #876); yalniz kayittaki alanlara dayanir.

    (1) Reponun SON ham kaydinin harness_note'u kapatilmis/silinmis kaynak diyorsa (load() bu kayitlari gecersiz
    sayip eler, bu yuzden ham kayit okunur); (2) son gecerli kaydi detect asamasinda clone_failed ise.
    """
    names: dict[str, str] = {}
    last_raw: dict[str, dict] = {}
    for r in raw:
        last_raw[r["repo"].lower()] = r
    for k, r in last_raw.items():
        note = _ascii_lower(r.get("harness_note") or "")
        if any(m in note for m in CLOSED_NOTE_MARKERS):
            names[k] = r["repo"]
    for k, r in latest(recs if recs is not None else [r for r in raw if not r.get("harness_note")]).items():
        if r.get("stage") == "detect" and r.get("class") == "clone_failed":
            names.setdefault(k, r["repo"])
    return sorted(names.values(), key=str.lower)


def record_log_text(rec: dict, log_dir: Path) -> Optional[str]:
    """Fix #919: kaydin gunlugu (`log_path` oncelikli, yoksa eski yol); dosya yoksa None."""
    path = record_log_file(rec, log_dir)
    return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else None


def load(path: Path) -> list[dict]:
    recs = []
    for rec in _read_raw(path):
        if rec.get("harness_note"):  # duzenek kaynakli gecersiz deneme (gunlukte aciklandi); repo yeniden denenir
            continue
        recs.append(rec)
    for r in recs:
        if r.get("verdict") == "fail" and r.get("log_tail") is not None:
            r["stage"] = stage_of(r.get("statuses") or [], bool(r.get("timed_out")), r["log_tail"])
            # Fix #213: ham sinif korunur (eskiden timed_out kayitlar timeout_<asama> olarak ezilirdi); sure asimi
            # kaydin `timed_out`/`timeout_reason` alanlarinda kalir ve raporda ayri sutunlarda gorunur.
            r["class"] = classify_log(r["log_tail"], r.get("stage"))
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


def _reason(r: dict) -> str:
    return r.get("timeout_reason") or "yok (eski kayıt)"


def timeout_cell(rows: list[dict]) -> str:
    """Bir sinifin zaman asimli denemeleri: 'silent:2, yok (eski kayıt):1'; hic yoksa '-'."""
    c = Counter(_reason(r) for r in rows if r.get("timed_out"))
    return ", ".join(f"{k}:{n}" for k, n in c.most_common()) or "-"


def timeout_rows(last: dict[str, dict]) -> list[list]:
    """timeout_reason -> repo sayisi ve o repolarin ham siniflari (iki bilgi de gorunur, biri digerini ezmez)."""
    by_reason: dict[str, list[dict]] = defaultdict(list)
    for r in last.values():
        if r.get("timed_out"):
            by_reason[_reason(r)].append(r)
    return [[k, len(v), ", ".join(f"{c}:{n}" for c, n in Counter(r.get("class") or "-" for r in v).most_common())]
            for k, v in sorted(by_reason.items(), key=lambda kv: -len(kv[1]))]


def split_rows(last: dict[str, dict], human: set, closed: list[str]) -> list[list]:
    """Fix #876: mevcut oranlara EK satirlar (statik hariç / statik / kapatilmis kaynak). Ayni 'insansiz' tanimi:
    insan girdisi gereken repolar paydadan cikar. Kapatilmis kaynaklar oranlardan cikarilmaz, yalniz ayrica sayilir."""
    def part(static: bool) -> tuple[int, int, int]:
        sel = {k: r for k, r in last.items() if (r.get("final_framework") in STATIC_FRAMEWORKS) == static}
        tried = sum(1 for k, r in sel.items() if r["verdict"] in ("success", "fail") and k not in human)
        ok = sum(1 for r in sel.values() if r["verdict"] == "success")
        return ok, tried, len(sel)
    ok_n, tried_n, _ = part(False)
    ok_s, tried_s, repos_s = part(True)
    return [
        ["Başarı oranı, insansız, statik siteler hariç (#876)", f"{pct(ok_n, tried_n)} ({ok_n}/{tried_n})"],
        ["Başarı oranı, insansız, yalnız statik siteler (#876)", f"{pct(ok_s, tried_s)} ({ok_s}/{tried_s})"],
        ["Statik site repo sayısı (#876)", repos_s],
        ["Statik çerçeveler (#876)", ", ".join(STATIC_FRAMEWORKS)],
        ["Kaynağı kapatılmış/silinmiş repo (oranlardan çıkarılmadı, #876)", len(closed)],
        ["Kaynağı kapatılmış/silinmiş repolar (#876)", ", ".join(closed) or "-"],
    ]


def redirect_external_rows(last: dict[str, dict]) -> list[list]:
    """Fix #902: kok 3xx'i dis/yayimlanmamis hedefe giden basarilar (`redirect_external`); yalniz ayri sayim satiri,
    oranlara katilmaz. Alan eski kayitlarda yok; hic kayit yoksa satir da yok."""
    n = sum(1 for r in last.values() if r.get("verdict") == "success" and r.get("redirect_external"))
    return [["Başarı, kökü dış/yayımlanmamış hedefe yönleniyor (şüpheli; oranlara dahil, Fix #902)", n]] if n else []


def published_image_rows(last: dict[str, dict]) -> list[list]:
    """Fix #943: son durumu success olup README'deki yayimlanmis imajla (HEAD kaynagi degil) alinan basarilar; yalniz ayri
    sayim satiri. Basari olcutu, sinif, eski kayitlar ve oranlar degismez; alan eski kayitlarda yok, kayit yoksa satir da yok."""
    n = sum(1 for r in last.values() if r.get("verdict") == "success" and r.get("published_image"))
    return [["Başarı, yayımlanmış imajla (HEAD değil, Fix #943)", n]] if n else []


def slow_success_rows(last: dict[str, dict]) -> list[list]:
    """Fix #926: son durumu success olup run_s urunun tek ust sure sinirini (CONTAINER_HEALTH_TIMEOUT_S) asan kayitlar.
    Yalniz ayri kanit sayimi; basari olcutu, sinif, eski kayitlar ve oranlar degismez. run_s yok/sayisal degilse sayilmaz."""
    n = 0
    for r in last.values():
        run_s = r.get("run_s")
        if (r.get("verdict") == "success" and isinstance(run_s, (int, float)) and not isinstance(run_s, bool)
                and run_s > CONTAINER_HEALTH_TIMEOUT_S):
            n += 1
    return [[f"Başarı, >{CONTAINER_HEALTH_TIMEOUT_S:.0f} sn süren (şüpheli; oranlara dahil, Fix #926)", n]] if n else []


def root_404_rows(last: dict[str, dict]) -> list[list]:
    """Fix #908: son durumu success olup yayimlanmis/sayisal TUM kok kodlari 404 olan kayitlar (hic 2xx/3xx kok yok).
    Yalniz ayri kanit sayimi; basari olcutu, sinif ve oranlar degismez. Cok portlu basarida bir port 2xx/3xx ise sayilmaz.
    (a) alt_route'ta en az bir portta status < 400 = rota dogrulandi; (b) alan yok (eski kayit) ya da hepsi None/>=400 = supheli."""
    ok = sus = 0
    for r in last.values():
        if r.get("verdict") != "success":
            continue
        codes = [c for c in (r.get("root_status") or {}).values() if isinstance(c, int) and not isinstance(c, bool)]
        if not codes or any(c != 404 for c in codes):
            continue
        alt = r.get("alt_route") or {}
        if any(isinstance(v, dict) and isinstance(v.get("status"), int) and v["status"] < 400 for v in alt.values()):
            ok += 1
        else:
            sus += 1
    rows = []
    if ok:
        rows.append(["Başarı, tüm kök portları 404 — bildirilen rota 2xx/3xx doğrulandı (oranlara dahil, Fix #908)", ok])
    if sus:
        rows.append(["Başarı, tüm kök portları 404 — alternatif rota kanıtı yok/doğrulanmadı "
                     "(şüpheli; oranlara dahil, Fix #908)", sus])
    return rows


def _phase_summary(rec: dict, log_dir) -> str:
    """Fix #928: kaydin gunlugundeki [PHASE] isaretlerinden tek satirlik ozet; dosya/isaret yoksa '-' (sure uydurulmaz)."""
    if not rec.get("log_path") and log_dir is None:
        return "-"
    try:
        from tools.trials.phases import record_phase_table
        t = record_phase_table(rec, log_dir if log_dir is not None else ".")
    except OSError:
        return "-"
    if not t:
        return "-"
    return "; ".join(f"{p['name']} {p['seconds']:.1f} sn" + (f" (açık x{p['open']})" if p["open"] else "")
                     for p in t["phases"]) + f"; son t=+{t['last_t']:.1f} sn"


def suspect_success_rows(last: dict[str, dict], log_dir=None) -> list[list]:
    """Fix #928: son durumu success olup #902 (redirect_external), #908 (tum kok portlari 404, alt_route<400 yok) ya da
    #926 (run_s > CONTAINER_HEALTH_TIMEOUT_S) olcutlerinden en az birine giren kayitlar; yalniz kanit tablosu, oranlar ayni.
    Satir: [Repo, Nedenler, Sure (sn), Kok / Kanit, Asama dokumu (#918)]."""
    rows = []
    for r in sorted(last.values(), key=lambda x: x["repo"].lower()):
        if r.get("verdict") != "success":
            continue
        reasons = []
        if r.get("redirect_external"):
            reasons.append("redirect_external")
        root = r.get("root_status") or {}
        codes = [c for c in root.values() if isinstance(c, int) and not isinstance(c, bool)]
        alt = r.get("alt_route") or {}
        if codes and all(c == 404 for c in codes) and not any(
                isinstance(v, dict) and isinstance(v.get("status"), int) and v["status"] < 400 for v in alt.values()):
            reasons.append("root_404_unverified")
        run_s = r.get("run_s")
        if isinstance(run_s, (int, float)) and not isinstance(run_s, bool) and run_s > CONTAINER_HEALTH_TIMEOUT_S:
            reasons.append(">900s")
        if not reasons:
            continue
        ev = [f"root_status={json.dumps(root, sort_keys=True)}" if root else "root_status=-"]
        if r.get("redirect_external"):
            ev.append(f"redirect_external={r['redirect_external']}")
        if alt:
            ev.append(f"alt_route={json.dumps(alt, sort_keys=True, ensure_ascii=False)}")
        has_run = isinstance(run_s, (int, float)) and not isinstance(run_s, bool)
        rows.append([r["repo"], ", ".join(reasons), f"{run_s:.1f}" if has_run else "-", "; ".join(ev),
                     _phase_summary(r, log_dir)])
    return rows


def render(recs: list[dict], closed: Optional[list[str]] = None, log_dir=None) -> str:
    if closed is None:
        closed = closed_sources(recs, recs)
    last = latest(recs)
    init = first(r for r in recs if r.get("source") == "sample")
    s = summary(recs)
    v = s["verdicts"]
    init_ok = sum(1 for r in init.values() if r["verdict"] == "success")
    init_tried = sum(1 for r in init.values() if r["verdict"] in ("success", "fail"))
    fails = [r for r in last.values() if r["verdict"] == "fail"]
    # Insan girdisi (veritabani, anahtar, dis servis) gereken repolar oranlara katilmaz: arac onlari tek basina
    # ayaga kaldiramaz; olcut "insansiz calisabilen repoda ayaga kalkti mi"dir.
    human = {k for k, r in last.items() if r["verdict"] == "fail" and counted_superclass(r) == "insan_girdisi"}
    auto_tried = s["tried"] - len(human)
    init_auto = [r for k, r in init.items() if k not in human and r["verdict"] in ("success", "fail")]
    init_auto_ok = sum(1 for r in init_auto if r["verdict"] == "success")
    suspect = suspect_success_rows(last, log_dir)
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
            ["İnsan girdisi gereken (oranlardan çıkarıldı)", len(human)],
            ["**Başarı oranı, insansız (son durum)**", f"{pct(s['success'], auto_tried)} ({s['success']}/{auto_tried})"],
            ["**Başarı oranı, insansız (ilk deneme)**",
             f"{pct(init_auto_ok, len(init_auto))} ({init_auto_ok}/{len(init_auto)})"],
            ["Başarı oranı (son durum, tümü)", s["rate"]],
            ["Başarı oranı (ilk deneme)", f"{pct(init_ok, init_tried)} ({init_ok}/{init_tried})"],
            ["Medyan çalıştırma süresi (sn)", run_times[len(run_times) // 2] if run_times else "-"],
            *split_rows(last, human, closed),
            *redirect_external_rows(last),
            *root_404_rows(last),
            *slow_success_rows(last),
            *published_image_rows(last),
        ]),
        *(["## Şüpheli başarılar (oranlara dahil, Fix #928)",
           table(["Repo", "Nedenler", "Süre (sn)", "Kök / Kanıt", "Aşama dökümü (#918)"], suspect)] if suspect else []),
        "## Ekosisteme göre (son durum)",
        table(["Ekosistem", "Repo", "Kapsam dışı", "Belirsiz", "Çalıştırıldı", "Başarılı", "Oran"],
              by_key(last, "ecosystem")),
        "## Algılanan framework'e göre (son durum)",
        table(["Framework", "Repo", "Kapsam dışı", "Belirsiz", "Çalıştırıldı", "Başarılı", "Oran"],
              by_key(last, "framework")),
        "## Zaman aşımı nedeni (son durum; Fix #211, eski kayıtlarda alan yok)",
        table(["timeout_reason", "Repo", "Ham sınıflar (Fix #213)"], timeout_rows(last)),
        "## Yıldız aralığına göre",
        table(["Yıldız", "Repo", "Kapsam dışı", "Belirsiz", "Çalıştırıldı", "Başarılı", "Oran"],
              by_key(last, "stars_bin")),
        "## Başarısızlık sınıfları (son durum)",
        "Sınıf ham sınıftır (Fix #213): süre aşımı sınıfı ezmez; 'Süre aşımı' sütunu o sınıftaki zaman aşımlı "
        "denemeleri timeout_reason ile gösterir (eski kayıtta alan yok).",
        table(["Sınıf", "Repo", "Aşama dağılımı", "Süre aşımı", "Örnekler"], [
            [cls, n, ", ".join(f"{k}:{c}" for k, c in Counter(r.get("stage") for r in fails if r["class"] == cls).items()),
             timeout_cell([r for r in fails if r["class"] == cls]),
             ", ".join([r["repo"] for r in fails if r["class"] == cls][:4])]
            for cls, n in Counter(r["class"] for r in fails).most_common()
        ]),
        "## Hata üst sınıfları (son durum)",
        "ortam: ana makine/kaynak eksikliği; insan_girdisi: gizli anahtar, veritabanı ya da dış servis gerekir; "
        "arac_siniri: kuralla çözülebilir, Repo Runner'ın kontrolünde.",
        table(["Üst sınıf", "Repo", "Sınıflar"], [
            [sup, n, ", ".join(f"{k}:{c}" for k, c in Counter(
                r["class"] for r in fails if counted_superclass(r) == sup).most_common())]
            for sup, n in Counter(counted_superclass(r) for r in fails).most_common()
        ]),
        "## Yeniden deneme çiftleri (aşama ilerlemesi)",
        "Seviye: algılama 0, kurulum 1, başlatma 2, sağlık 3, sunucu ayakta ama 5xx 3.5, başarı 4. "
        "Önce: repo'nun ilk kaydı; sonra: son kaydı.",
        table(["Repo", "Önce", "Sonra", "Sonraki commit", "Seviye farkı"], rerun_rows(recs)),
        "## Kapsam dışı nedenleri",
        table(["Sınıf", "Repo"], [[k, n] for k, n in Counter(
            r.get("framework") for r in last.values() if r["verdict"] == "out_of_scope").most_common()]),
        "## Commit'e göre başarı (o commit'le alınan denemeler)",
        table(["Commit", "Çalıştırıldı", "Başarılı", "Oran"], commit_rows(recs)),
    ]
    return "\n\n".join(parts) + "\n"


STAGE_LEVEL = {"detect": 0, "install": 1, "start": 2, "health": 3}


def level(r: dict) -> Optional[float]:
    """Denemenin ulastigi en ileri asama (K6). Kapsam disi/belirsiz icin None."""
    if r["verdict"] == "success":
        return 4.0
    if r["verdict"] != "fail":
        return None
    if r.get("class") == "server_error_5xx":
        return 3.5
    return float(STAGE_LEVEL.get(r.get("stage") or "", 0))


def _state(r: dict) -> str:
    if r["verdict"] == "fail":
        return f"fail {r.get('stage')}/{r.get('class')} ({counted_superclass(r)})"
    return r["verdict"] if r["verdict"] != "out_of_scope" else f"out_of_scope ({r.get('framework')})"


def rerun_rows(recs: list[dict]) -> list[list]:
    rerun_repos = {r["repo"].lower() for r in recs if r.get("source") == "rerun"}
    by_repo: dict[str, list[dict]] = defaultdict(list)
    for r in recs:
        if r["repo"].lower() in rerun_repos:
            by_repo[r["repo"].lower()].append(r)
    rows = []
    for runs in by_repo.values():
        before, after = runs[0], runs[-1]
        if before is after:
            continue
        lb, la = level(before), level(after)
        diff = f"{la - lb:+.1f}" if lb is not None and la is not None else "sınıf değişti"
        rows.append([after["repo"], _state(before), _state(after), after["commit"], diff])
    return sorted(rows, key=lambda row: row[0].lower())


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
    text = render(load(a.results), closed_sources(_read_raw(a.results), load(a.results)))
    if a.out:
        a.out.write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
