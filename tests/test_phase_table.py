"""tools/trials/phase_table.py: sahte results/queue/leftovers ve sahte git ile kapanis tablosu."""
import json
import sys
from pathlib import Path

import pytest

from tools.trials import phase_table, report

CLASSIFY_SRC = (Path(phase_table.__file__).parent / "classify.py").read_text(encoding="utf-8")

ERR_5XX = ["GET / HTTP/1.1 500 Internal Server Error"]
MISSING_KEY = ['key not found: "SECRET_KEY" (KeyError)']
OTHER = ["something exploded"]


def rec(repo, at, verdict="fail", log=None, statuses=("running",), **kw):
    r = {"repo": repo, "at": at, "verdict": verdict, "commit": "abc", "statuses": list(statuses),
         "log_tail": log if log is not None else OTHER, "source": "sample"}
    r.update(kw)
    return r


# 11 repo: her sonuc turu icin en az bir ornek (evre basinda hepsi basarisiz).
REPOS = ["o/solved", "o/advanced", "o/scoped", "o/human", "o/left", "o/open", "o/queued", "o/noqueue",
         "o/queued2", "o/gone", "o/ok"]
BASE_RESULTS = "\n".join(json.dumps(rec(r, 100 + i)) for i, r in enumerate(REPOS[:-1])) + "\n" + json.dumps(
    rec("o/ok", 120, verdict="success")) + "\n"
NEW = [
    rec("o/solved", 200, verdict="success", log=[]),
    rec("o/advanced", 201, statuses=("installing", "running"), timed_out=True),  # start -> health
    rec("o/scoped", 202, verdict="out_of_scope", log=[], framework="x"),
    rec("o/human", 203, log=MISSING_KEY),
    rec("o/left", 204),  # leftovers.md'de
    rec("o/open", 205),  # ayni sinif/asama: hala acik
    rec("o/gone", 206, verdict="error", log=None),  # klon hatasi: gecersiz deneme
]


@pytest.fixture(autouse=True)
def _fresh_caches():
    phase_table.reset_caches()
    yield
    phase_table.reset_caches()


def fake_git_factory(classify_calls):
    def fake_git(*args):
        classify_calls.append(args)
        if args[0] == "rev-list":  # Fix #930: bos ata cizgesi -> tekli git log yoluna duser
            return ""
        if args[0] == "log":
            return args[-1] + "\n"
        assert args[0] == "show"
        ref = args[1]
        if ref.endswith(":docs/trial-runs/results.jsonl"):
            return BASE_RESULTS
        if ref.endswith(":tools/trials/classify.py"):
            return CLASSIFY_SRC
        raise AssertionError(ref)
    return fake_git


def setup(tmp_path):
    res = tmp_path / "results.jsonl"
    lines = [json.dumps(r) for r in [rec(x, 100 + i) for i, x in enumerate(REPOS[:-1])]]
    lines += [json.dumps(rec("o/ok", 120, verdict="success"))]
    lines += ["{bozuk json satiri", "", json.dumps(rec("o/x", 1)).replace("}", "", 1)]  # ayristirilamaz
    lines += [json.dumps(r) for r in NEW]
    res.write_text("\n".join(lines) + "\n", encoding="utf-8")
    q = tmp_path / "queue.txt"
    q.write_bytes("\ufeffo/other\r\no/queued\r\no/queued2\r\n".encode("utf-8"))
    lo = tmp_path / "leftovers.md"
    lo.write_text("o/left | start_unknown | neden\n", encoding="utf-8")
    return res, q, lo


def snapshot(paths):
    return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in paths}


def test_outcomes_counts_and_rate(tmp_path, monkeypatch):
    res, q, lo = setup(tmp_path)
    calls = []
    monkeypatch.setattr(phase_table, "git", fake_git_factory(calls))
    d = phase_table.build(res, q, lo, "BASE", "BASE^", resolve=lambda c: c)
    by = {r["repo"]: r for r in d["rows"]}
    assert d["start_n"] == 10 and "o/ok" not in by
    want = {"o/solved": "çözüldü", "o/advanced": "ilerledi", "o/scoped": "kapsam dışına alındı",
            "o/human": "insan girdisi", "o/left": "leftovers.md'de", "o/open": "hâlâ açık",
            "o/queued": "henüz yeniden denenmedi", "o/queued2": "henüz yeniden denenmedi",
            "o/noqueue": "henüz yeniden denenmedi", "o/gone": "henüz yeniden denenmedi"}
    assert "geçersiz deneme" in by["o/gone"]["detail"]
    assert by["o/noqueue"]["detail"] == "kuyruktan çekildi, kayıt yok"
    assert {k: v["outcome"] for k, v in by.items()} == want
    assert by["o/queued"]["detail"] == "kuyrukta #2" and by["o/queued2"]["detail"] == "kuyrukta #3"
    assert sum(d["counts"].values()) == 10
    assert d["queue_lines"] == 3  # BOM'lu ilk satir dahil
    # ayristirilamayan satirlar atlandi: 10 + ok + 6 yeni kayit
    assert d["records"] == 10 + 1 + len(NEW)
    # git yalniz show ile ve yalniz iki dosya icin cagrildi
    assert all(c[0] == "show" for c in calls) and len(calls) == 2


def test_rate_matches_report(tmp_path, monkeypatch):
    res, q, lo = setup(tmp_path)
    monkeypatch.setattr(phase_table, "git", fake_git_factory([]))
    d = phase_table.build(res, q, lo, "BASE", "BASE^")
    text = report.render(report.load(res))
    rt = d["rate"]
    assert f"{rt['pct']} ({rt['success']}/{rt['auto']})" in text
    assert rt["human"] == 1 and rt["success"] == 2  # o/ok ve o/solved; o/human insan girdisi


def test_rules_table_and_render(tmp_path, monkeypatch):
    res, q, lo = setup(tmp_path)
    monkeypatch.setattr(phase_table, "git", fake_git_factory([]))
    monkeypatch.setattr(phase_table, "RULES", [("#1", "abc", ["o/solved", "o/ok", "o/hic"])])
    d = phase_table.build(res, q, lo, "BASE", "BASE^", resolve=lambda c: c + "1")
    r = {x["repo"]: x for x in d["rules"]}
    assert r["o/solved"]["result"].startswith("çözüldü") and r["o/solved"]["commit"] == "abc1"
    assert "evre başı kümesi dışı; şimdi success" in r["o/ok"]["result"]
    assert "kayıt yok" in r["o/hic"]["result"]
    out = phase_table.render(d, "BASE", "BASE^")
    assert "| #1 | abc1 | o/solved |" in out and "| çözüldü | 1 |" in out


def test_main_is_read_only(tmp_path, monkeypatch, capsys):
    res, q, lo = setup(tmp_path)
    monkeypatch.setattr(phase_table, "git", fake_git_factory([]))
    before = snapshot([res, q, lo])
    files_before = sorted(p.name for p in tmp_path.iterdir())
    rc = phase_table.main(["--results", str(res), "--queue", str(q), "--leftovers", str(lo), "--base", "BASE"])
    assert rc == 0
    assert snapshot([res, q, lo]) == before
    assert sorted(p.name for p in tmp_path.iterdir()) == files_before
    out = capsys.readouterr().out
    assert "Evre başı kümesi (arac_siniri): **10**" in out and "İnsansız başarı oranı" in out


def test_git_wrapper_only_allows_show_and_log():
    import pytest
    with pytest.raises(ValueError):
        phase_table.git("push")
    assert "tools.trials.phase_table" in sys.modules


# --- --backend-started: "kural etkin miydi" sutunu (git zamanlari sahte) ---
COMMIT_TS = 150.0  # o/solved kaydi (at=200) sonra; o/ok kaydi (at=120) once


def _rules_setup(tmp_path, monkeypatch):
    res, q, lo = setup(tmp_path)
    monkeypatch.setattr(phase_table, "git", fake_git_factory([]))
    monkeypatch.setattr(phase_table, "RULES", [("#1", "abc", ["o/solved", "o/ok", "o/hic"])])
    return res, q, lo


def test_active_column_evet_hayir_kayit_yok(tmp_path, monkeypatch):
    res, q, lo = _rules_setup(tmp_path, monkeypatch)
    d = phase_table.build(res, q, lo, "BASE", "BASE^", resolve=lambda c: c, backend_started=160.0,
                          commit_time=lambda c: COMMIT_TS)
    a = {r["repo"]: r["active"] for r in d["rules"]}
    assert a == {"o/solved": "evet", "o/ok": "hayır", "o/hic": "kayıt yok"}
    out = phase_table.render(d, "BASE", "BASE^")
    assert "| kural etkin miydi |" in out and "| o/hic |" in out and out.count("| evet |") == 1


def test_active_hayir_when_backend_older_than_commit(tmp_path, monkeypatch):
    res, q, lo = _rules_setup(tmp_path, monkeypatch)
    d = phase_table.build(res, q, lo, "BASE", "BASE^", resolve=lambda c: c, backend_started=100.0,
                          commit_time=lambda c: COMMIT_TS)
    a = {r["repo"]: r["active"] for r in d["rules"]}
    assert a["o/solved"] == "hayır" and a["o/hic"] == "kayıt yok"


def test_no_arg_output_unchanged(tmp_path, monkeypatch):
    res, q, lo = _rules_setup(tmp_path, monkeypatch)
    plain = phase_table.render(phase_table.build(res, q, lo, "BASE", "BASE^", resolve=lambda c: c), "BASE", "BASE^")
    assert "kural etkin miydi" not in plain
    assert "| Fix | commit | repo | sonuç |\n|---|---|---|---|\n" in plain
    # bagimsiz kontrol: sutunsuz tablo satirlari 4 hucreli
    rows = [ln for ln in plain.splitlines() if ln.startswith("| #1 |")]
    assert rows and all(ln.count("|") == 5 for ln in rows)


def test_main_backend_started_uses_git_log_only(tmp_path, monkeypatch, capsys):
    res, q, lo = _rules_setup(tmp_path, monkeypatch)
    calls = []

    def fg(*args):
        calls.append(args[0])
        if args[0] == "log" and "%ct" in args[-2]:
            return "150\n"
        return fake_git_factory([])(*args)
    monkeypatch.setattr(phase_table, "git", fg)
    rc = phase_table.main(["--results", str(res), "--queue", str(q), "--leftovers", str(lo), "--base", "BASE",
                           "--backend-started", "1970-01-01T00:02:40+00:00"])
    assert rc == 0 and set(calls) <= {"show", "log", "rev-list"}
    assert "| kural etkin miydi |" in capsys.readouterr().out


# --- #187/#188/#189/#192 eslemeleri (gercek RULES tablosu) ---
def test_real_rules_cover_second_round_fixes():
    rules = {fix: (commit, repos) for fix, commit, repos in phase_table.RULES}
    assert rules["#187"][0] == "fca6aa1" and "joinfaces/joinfaces" in rules["#187"][1]
    assert len(rules["#187"][1]) == 7
    assert rules["#188"] == ("02863d4", ["metaflop/metaflop-www", "myokoym/aozorasearch"])
    assert rules["#189"] == ("185841c", ["openwaka/openwaka", "opennavo/OpenNavo", "analogjs/analog"])
    assert rules["#192"] == ("c3a2e8e", ["rari-build/rari", "qarax/qarax"])
    assert rules["#194"] == ("a1a6325", ["scalatra/scalatra", "CoelacanthusHex/blog", "DanielSarmiento04/kairos-rs"])
    assert rules["#195"] == ("1e85954", ["otusoa/lism-ui-vue", "sveltekit-i18n/lib", "vivliostyle/vivliostyle-cli"])
    assert rules["#196"] == ("f01b3ac", ["xichan96/dinotty", "MateoCerquetella/agentum"])
    assert rules["#197"] == ("3d97222", ["entur/anshar", "geoserver/geoserver-cloud"])
    assert rules["#198"] == ("41ae84a", ["Authkestra/authkestra", "actix/actix-extras"])
    assert rules["#207"] == ("0211c36", ["OpenDominion/OpenDominion", "RetroAchievements/RAWeb"])
    assert rules["#209"] == ("baf6da4", ["jgthms/css-reference", "jgthms/html-reference"])
    assert rules["#210"] == ("02166f5", ["RetroAchievements/RAWeb", "liberusoftware/project-real-estate-laravel-php-filament"])
    assert rules["#214"] == ("1272bf3", ["palavido-dev/gratis-gis", "Nerimity/nerimity-server"])
    assert rules["#215"] == ("c5b4e5f", ["nuxt-modules/mcp-toolkit", "besidka/besidka"])
    assert rules["#216"] == ("fa5240d", ["ppxb/miyabi"])
    assert rules["#217"] == ("376328e", ["roshan-raj/Alumni-Connect"])
    assert rules["#218"] == ("00d4f53", ["Nerimity/nerimity-server"])
    assert rules["#219"] == ("a533845", ["sh1nj1/collavre"])
    assert rules["#220"] == ("f4eb706", ["rladies/rladiesguide"])
    assert rules["#221"] == ("0fcccf3", ["geoserver/geoserver-cloud"])
    assert rules["#222"] == ("2f7b955", ["seuros/jsonrpc-rails"])
    assert rules["#223"] == ("f60754f", ["avenvail/avenvail"])
    assert rules["#224"] == ("410b4f2", ["iloveitaly/python-starter-template"])
    assert rules["#258"] == ("74cd3e4", ["cloudcmd/deepword", "kromatv/kroma", "openwaka/openwaka", "pretalx/pretalx"])
    assert rules["#259"] == ("8fa379b", ["Hikarinagi/web"])
    assert rules["#260"] == ("c7895f3", ["vitejs/devtools"])
    assert rules["#261"] == ("9202a5a", ["oekazuma/svelte-meta-tags"])
    assert rules["#262"] == ("56de32e", ["BlackShoreTech/gittok.dev"])
    assert rules["#263"] == ("906ad17", ["xichan96/dinotty"])
    assert rules["#264"] == ("1a0ecc2", ["ChurtLabs/FlintTrade"])
    assert rules["#265"] == ("0a282e6", ["endoflife-date/endoflife.date"])
    assert rules["#266"] == ("3a6d12d", ["foxlau/react-router-better-auth"])
    assert rules["#267"] == ("447b051", ["liberusoftware/project-real-estate-laravel-php-filament", "durable-workflow/waterline"])
    assert rules["#268"] == ("f4ab476", ["go-eagle/eagle", "snowmerak/dbsc-go"])
    assert rules["#269"] == ("842c2c1", ["analogjs/analog"])
    assert rules["#270"] == ("4731182", ["lobsters/lobsters", "AlchemyCMS/alchemy_cms", "ilkertoklu/rokapi"])
    assert rules["#271"] == ("52c5a6a", ["ElixirTeSS/TeSS", "archtechx/tenancy"])
    assert rules["#272"] == ("f9fc0d4", ["liaotxcn/Weave", "boxwise/boxtribute"])
    assert rules["#274"] == ("551180a", ["statamic/statamic", "reviactyl/panel", "durable-workflow/waterline"])
    assert "#273" not in rules  # denendi, geri alindi
    # tek tek tekil: ayni Fix iki kez yok, ayni (Fix, repo) cifti tekrar etmiyor
    pairs = [(f, r.lower()) for f, _, repos in phase_table.RULES for r in repos]
    assert len(pairs) == len(set(pairs))
    assert len({f for f, _, _ in phase_table.RULES}) == len(phase_table.RULES)


def test_new_rules_appear_with_backend_started_column(tmp_path, monkeypatch):
    res, q, lo = setup(tmp_path)
    monkeypatch.setattr(phase_table, "git", fake_git_factory([]))
    # o/ok kaydi (at=120) ve hic kaydi olmayan repolar: gercek RULES, sahte commit zamani 150
    d = phase_table.build(res, q, lo, "BASE", "BASE^", resolve=lambda c: c, backend_started=160.0,
                          commit_time=lambda c: 150.0)
    fixes = {r["fix"] for r in d["rules"]}
    assert {"#187", "#188", "#189", "#192"} <= fixes
    assert all(r["active"] == "kayıt yok" for r in d["rules"] if r["fix"] in ("#188", "#189", "#192"))
    out = phase_table.render(d, "BASE", "BASE^")
    assert "| #192 | c3a2e8e | qarax/qarax |" in out and "| kural etkin miydi |" in out


# --- --closing (Madde 9): tek kategori, oncelik, oran ---
def test_closing_one_example_per_category(tmp_path, monkeypatch):
    res, q, lo = setup(tmp_path)
    monkeypatch.setattr(phase_table, "git", fake_git_factory([]))
    d = phase_table.build(res, q, lo, "BASE", "BASE^")
    got = {r["repo"]: r["closing"] for r in d["rows"]}
    assert got == {"o/solved": "çözüldü", "o/advanced": "ilerledi", "o/scoped": "kapsam dışına alındı",
                   "o/human": "insan girdisi", "o/left": "leftovers", "o/open": "hâlâ açık",
                   "o/queued": "kuyrukta", "o/queued2": "kuyrukta",
                   "o/noqueue": "hâlâ açık", "o/gone": "hâlâ açık"}
    assert sum(phase_table.Counter(got.values()).values()) == d["start_n"]  # her repo tek kategori
    assert set(got.values()) == set(phase_table.CLOSING)


def test_closing_out_of_scope_library_and_cli():
    base = rec("o/a", 1)
    lib = rec("o/a", 2, verdict="out_of_scope", log=[], framework="library")
    cli = rec("o/a", 3, log=["Usage: tool [flags]"])
    cli["class"] = "cli_not_server"
    for now in (lib, cli):
        assert phase_table.closing_category("o/a", base, now, [], set()) == "kapsam dışına alındı"


def test_closing_priority_success_beats_leftovers_and_queue(tmp_path, monkeypatch):
    res, q, lo = setup(tmp_path)
    # o/left leftovers'ta (ve kuyrukta), sonra success
    with res.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec("o/left", 300, verdict="success", log=[])) + "\n")
    q.write_text("o/left\no/queued\n", encoding="utf-8")
    monkeypatch.setattr(phase_table, "git", fake_git_factory([]))
    d = phase_table.build(res, q, lo, "BASE", "BASE^")
    got = {r["repo"]: r["closing"] for r in d["rows"]}
    assert got["o/left"] == "çözüldü"
    # leftovers kuyruktan once gelir
    base = rec("o/x", 1)
    assert phase_table.closing_category("o/x", base, base, ["o/x"], {"o/x"}) == "leftovers"
    assert phase_table.closing_category("o/x", base, base, ["o/x"], set()) == "kuyrukta"


def test_closing_rate_and_render(tmp_path, monkeypatch, capsys):
    res, q, lo = setup(tmp_path)
    monkeypatch.setattr(phase_table, "git", fake_git_factory([]))
    before = snapshot([res, q, lo])
    rc = phase_table.main(["--closing", "--results", str(res), "--queue", str(q), "--leftovers", str(lo),
                           "--base", "BASE"])
    out = capsys.readouterr().out
    assert rc == 0 and snapshot([res, q, lo]) == before
    rt = phase_table.build(res, q, lo, "BASE", "BASE^")["rate"]
    assert rt["success"] == 2 and rt["human"] == 1 and rt["auto"] == rt["tried"] - 1
    assert f"**{rt['pct']}** ({rt['success']}/{rt['auto']})" in out
    assert "**56.2%** (162/288)" in out and f"başarı {rt['success'] - 162:+d}" in out
    assert "| çözüldü | 1 |" in out and "| **toplam** | 10 |" in out
    assert "| repo | evre başı sınıf | son sınıf | son kayıt saati | kategori | ilgili Fix |" in out


def test_madde_10p_rules_map_to_their_repos():
    rules = {fix: (commit, repos) for fix, commit, repos in phase_table.RULES}
    assert rules["#307"] == ("1512100", ["usetrmnl/kuroshiro"])
    assert rules["#308"] == ("10d330d", ["Shmakov/Honeypot"])
    assert rules["#309"] == ("a22fa43", ["itpropro/nuxt-oidc-auth"])


def test_madde_10aw_rules_map_to_their_repos():
    rules = {fix: (commit, repos) for fix, commit, repos in phase_table.RULES}
    assert rules["#361"] == ("a028a5b", ["Nerimity/nerimity-server"])
    assert rules["#362"] == ("e686e51", ["OpenLightingProject/open-fixture-library"])


def test_madde_10ax_rule_maps_to_its_repos():
    rules = {fix: (commit, repos) for fix, commit, repos in phase_table.RULES}
    assert rules["#363"] == ("5cf82ae", ["Nerimity/nerimity-server", "yshmarov/moneygun"])


def test_madde_10bb_rules_map_to_their_repos():
    rules = {fix: (commit, repos) for fix, commit, repos in phase_table.RULES}
    assert rules["#535"] == ("d8c67a7", ["code4romania/redirectioneaza"])
    assert rules["#461"] == ("57b9bcd", ["steponeerror/ip-radar"])
    assert rules["#533"][1] == ["All-Rated-Extreme-Demon-List/aredl-backend-v2"]


# --- Madde 10bc: #368-#535 urun commit'lerinin tamami RULES'ta ---
# Bu numaralarla backend/ ya da tools/ degistiren bir commit yok (numara ayrilmis, kullanilmamis).
UNUSED_FIX_NUMBERS = (set(range(369, 400)) | set(range(413, 420)) | set(range(429, 440)) | set(range(448, 460))
                      | set(range(475, 480)) | set(range(498, 520)))


def test_madde_10bc_rules_cover_every_product_fix_368_to_535():
    ids = {f for f, _, _ in phase_table.RULES}
    expected = {f"#{n}" for n in range(368, 536) if n not in UNUSED_FIX_NUMBERS}
    assert expected <= ids, sorted(expected - ids)
    assert not {f"#{n}" for n in UNUSED_FIX_NUMBERS} & ids  # kanitsiz numara uretilmez
    assert len(ids) == len(phase_table.RULES)


def test_madde_10bc_rules_map_to_their_repos():
    rules = {fix: (commit, repos) for fix, commit, repos in phase_table.RULES}
    assert rules["#400"] == ("02843d8", ["BenLorantfy/nestjs-zod"])
    assert rules["#421"][0] == "05ed3d3" and "terrakube-io/terrakube" in rules["#421"][1]
    assert rules["#462"] == ("7ec369d", ["letsrevel/revel-backend"])
    assert rules["#463"] == ("7ec369d", ["exa-studio/ApiVault"])
    assert rules["#486"][1][2] == "palavido-dev/gratis-gis"
    assert rules["#496"] == ("e3d242a", ["klinux/gocdnext", "euanwm/OpenWeightlifting"])
    assert rules["#520"] == ("313735e", ["ElixirTeSS/TeSS"])
    assert rules["#522"] == ("1116658", ["DFE-Digital/early-years-foundation-recovery"])
    assert rules["#534"] == ("6fad486", ["All-Rated-Extreme-Demon-List/aredl-backend-v2"])
    # repo kaniti olmayan iki kural bos liste tasir
    assert rules["#467"][1] == [] and rules["#497"][1] == []


def test_madde_10bc_every_rule_commit_is_an_ancestor_of_head():
    import subprocess
    root = Path(phase_table.__file__).resolve().parents[2]
    head = subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", "HEAD"], capture_output=True)
    if head.returncode != 0:
        import pytest
        pytest.skip("git deposu yok")
    for fix, commit, _ in phase_table.RULES:
        p = subprocess.run(["git", "-C", str(root), "merge-base", "--is-ancestor", commit, "HEAD"],
                           capture_output=True)
        if p.returncode == 128:  # sığ klon: commit nesnesi yok
            continue
        assert p.returncode == 0, (fix, commit)


def test_madde_10bc_new_rules_map_to_their_repos():
    rules = {fix: (commit, repos) for fix, commit, repos in phase_table.RULES}
    assert rules["#536"] == ("b9d5266", ["davefx/clipboardwire"])
    assert "#537" not in rules  # geri alindi: blaizio denetimi bilincli aciyor (NuGetAudit=true)


def test_madde_10bd_rules_map_to_their_repos():
    rules = {fix: (commit, repos) for fix, commit, repos in phase_table.RULES}
    assert rules["#538"] == ("1ce4f89", ["code4romania/redirectioneaza"])
    assert rules["#539"] == ("4c206d0", ["ElixirTeSS/TeSS"])
    assert "#537" not in rules


def test_madde_10be_rules_cover_merged_fixes_540_to_595():
    rules = {fix: (commit, repos) for fix, commit, repos in phase_table.RULES}
    expected = {f"#{n}" for n in (*range(540, 563), *range(570, 582), *range(590, 596))}
    assert expected <= set(rules), sorted(expected - set(rules))
    assert not {f"#{n}" for n in range(563, 570)} & set(rules)  # kullanilmamis numara uretilmez
    assert rules["#578"] == ("048fe6c", ["mCaptcha/mCaptcha", "rust-ui/ui"])
    assert rules["#580"] == ("133135f", ["Crossmint/crossmint-sdk"])
    assert rules["#595"][1] == ["davidefiocco/streamlit-fastapi-model-serving", "mason369/AI-RVC"]
    assert len({f for f, _, _ in phase_table.RULES}) == len(phase_table.RULES)


def test_madde_10bf_rules_include_640_for_daiv():
    rules = {fix: (commit, repos) for fix, commit, repos in phase_table.RULES}
    assert rules["#640"] == ("3d009b6", ["srtab/daiv"])
    assert {"#591", "#592", "#593", "#594"} <= set(rules)
    assert len({f for f, _, _ in phase_table.RULES}) == len(phase_table.RULES)


def test_madde_10bg_rules_include_643_and_620():
    rules = {fix: (commit, repos) for fix, commit, repos in phase_table.RULES}
    assert rules["#644"][0] == "d3c9b48" and "iloveitaly/python-starter-template" in rules["#644"][1]
    assert rules["#620"] == ("776b2f0", ["mason369/AI-RVC"])
    assert len({f for f, _, _ in phase_table.RULES}) == len(phase_table.RULES)


def test_madde_10bh_rules_include_641_to_643_and_645():
    rules = {fix: (commit, repos) for fix, commit, repos in phase_table.RULES}
    assert rules["#641"] == ("c038bb6", ["srtab/daiv"])
    assert rules["#642"] == ("5eb787e", ["srtab/daiv"])
    assert rules["#643"] == ("85bdd52", ["bitmakerla/estela"])
    assert rules["#645"] == ("aefe59e", ["myccarl/ai-shortVideo-pipeline"])
    assert rules["#644"][0] == "d3c9b48"
    assert len({f for f, _, _ in phase_table.RULES}) == len(phase_table.RULES)


def test_madde_10bl_rules_map_to_their_repos():
    rules = {fix: (commit, repos) for fix, commit, repos in phase_table.RULES}
    assert rules["#682"] == ("8e451f0", ["OpenLightingProject/open-fixture-library"])
    assert rules["#683"] == ("a8cb0d5", ["opennavo/OpenNavo"])
    assert rules["#684"] == ("8f066aa", ["eusonlito/GPS-Tracker"])
    assert rules["#685"] == ("a04c071", ["katayama8000/axum-ddd-rust"])
    assert rules["#741"] == ("6de1f38", ["Breeze/temphire.angular"])
    assert rules["#742"] == ("bf6ebf8", ["Monamoxie/metton-app"])
    assert rules["#743"] == ("ae5abc0", ["bitmakerla/estela"])
    assert rules["#740"][0] == "751ecea" and rules["#680"][0] == "76652ac"
    assert len({f for f, _, _ in phase_table.RULES}) == len(phase_table.RULES)


def test_madde_10bs_rules_include_788_for_terrakube_and_789_for_kroma():
    rules = {fix: (commit, repos) for fix, commit, repos in phase_table.RULES}
    assert rules["#788"] == ("cbbe641", ["terrakube-io/terrakube"])
    assert rules["#789"] == ("a5a1be1", ["kromatv/kroma"])
    assert {"#798", "#799"} <= set(rules)
    assert len({f for f, _, _ in phase_table.RULES}) == len(phase_table.RULES)


def test_madde_10ce_rules_include_787_and_840_from_the_same_commit():
    rules = {fix: (commit, repos) for fix, commit, repos in phase_table.RULES}
    assert rules["#787"][0] == rules["#840"][0] == "b9bd334"
    assert {"OregonDigital/OD2", "capell-app/capell", "baotoq/micro-commerce"} <= set(rules["#787"][1])
    assert "geoserver/geoserver-cloud" in rules["#787"][1] and rules["#840"][1] == ["geoserver/geoserver-cloud"]
    assert len({f for f, _, _ in phase_table.RULES}) == len(phase_table.RULES)


def test_madde_10cf_rules_include_841_from_652ae05():
    rules = {r[0]: (r[1], r[2]) for r in phase_table.RULES}
    assert rules["#841"] == ("652ae05", ["geoserver/geoserver-cloud"])


def test_madde_10cf_rules_include_842_from_00cd360():
    rules = {r[0]: (r[1], r[2]) for r in phase_table.RULES}
    assert rules["#842"] == ("00cd360", ["rajadilipkolli/spring-boot-microservices-series-v2"])
    assert len({f for f, _, _ in phase_table.RULES}) == len(phase_table.RULES)


def test_madde_10cg_rules_include_843_from_4da253c():
    rules = {r[0]: (r[1], r[2]) for r in phase_table.RULES}
    assert rules["#843"] == ("4da253c", ["simonneutert/sinatras-skeleton"])
    assert len({f for f, _, _ in phase_table.RULES}) == len(phase_table.RULES)


def test_madde_10cg_rules_include_844_from_ae57e69():
    rules = {r[0]: (r[1], r[2]) for r in phase_table.RULES}
    assert rules["#844"] == ("ae57e69", ["qarax/qarax"])
    assert len({f for f, _, _ in phase_table.RULES}) == len(phase_table.RULES)


def test_madde_10cg_rules_include_845_846_for_qarax():
    rules = {r[0]: (r[1], r[2]) for r in phase_table.RULES}
    assert rules["#845"] == ("b1f95c3", ["qarax/qarax"])
    assert rules["#846"] == ("9b88fc8", ["qarax/qarax"])
    assert len({f for f, _, _ in phase_table.RULES}) == len(phase_table.RULES)


def test_madde_10ch_rules_include_847_for_openweightlifting():
    rules = {r[0]: (r[1], r[2]) for r in phase_table.RULES}
    assert rules["#847"] == ("8187493", ["euanwm/OpenWeightlifting"])
    assert len({f for f, _, _ in phase_table.RULES}) == len(phase_table.RULES)


def test_madde_10ch_rules_include_848_for_openweightlifting():
    rules = {r[0]: (r[1], r[2]) for r in phase_table.RULES}
    assert rules["#848"] == ("64b28f2", ["euanwm/OpenWeightlifting"])
    assert len({f for f, _, _ in phase_table.RULES}) == len(phase_table.RULES)


# ---- Fix #918: tools/trials/phases.py (asama basina sure tablosu); ayni dosyaya yalniz ekleme ----

def test_phases_new_log_table(tmp_path):
    from tools.trials import phases
    log = tmp_path / "o__r__abc.log"
    log.write_text("\n".join([
        "--> Step 1: Preparing repository...", "[PHASE] clone start t=+0.0", "[PHASE] clone end t=+4.5",
        "[PHASE] install start t=+5.0", "[PHASE] install end t=+65.0", "[PHASE] install start t=+66.0",
        "[PHASE] install end t=+70.0", "[PHASE] health start t=+71.0"]), encoding="utf-8")
    t = phases.phase_table(log)
    rows = {r["name"]: r for r in t["phases"]}
    assert [r["name"] for r in t["phases"]] == ["clone", "install", "health"]
    assert (rows["clone"]["seconds"], rows["clone"]["count"], rows["clone"]["open"]) == (4.5, 1, 0)
    assert (rows["install"]["seconds"], rows["install"]["count"]) == (64.0, 2)
    assert rows["health"]["open"] == 1 and rows["health"]["seconds"] == 0.0 and t["last_t"] == 71.0
    out = phases.render(t)
    assert "açık x1" in out and "kapalı" in out


def test_phases_old_log_has_no_data(tmp_path, capsys):
    from tools.trials import phases
    log = tmp_path / "old.log"
    log.write_text("--> Step 1: Preparing repository...\n[SUCCESS] Application is live\n", encoding="utf-8")
    assert phases.phase_table(log) is None
    assert phases.render(None) == "aşama verisi yok"
    assert phases.main([str(log)]) == 0
    assert capsys.readouterr().out.strip() == "aşama verisi yok"


def test_phases_regex_matches_product_marks():
    from backend.services import phase_marks
    from tools.trials import phases
    assert phases.PHASE_RE.pattern == phase_marks.PHASE_RE.pattern
