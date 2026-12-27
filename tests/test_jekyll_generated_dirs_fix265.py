"""Fix #265: eklentinin yazdigi .gitignore'lu dizin Jekyll okumasindan konteynerdeki ek yapilandirmayla dislanir."""
from backend.services import polyglot

PLUGIN_W = "API_DIR = 'api'.freeze\nFileUtils.mkdir_p(File.join(API_DIR, 'x'))\nFile.open('api/a.json', 'w') { |f| f.puts 1 }\n"
CFG = "title: x\nexclude:\n  - bin\n  - Gemfile\n\ninclude:\n  - _redirects\n"


def _repo(root, cfg=CFG, ignore="_site\napi/\ncalendar/\n", plugins=None):
    (root / "_plugins").mkdir()
    (root / "Gemfile").write_text('gem "jekyll"\n', encoding="utf-8")
    (root / "_config.yml").write_text(cfg, encoding="utf-8")
    (root / ".gitignore").write_text(ignore, encoding="utf-8")
    for name, text in (plugins if plugins is not None else {"gen.rb": PLUGIN_W}).items():
        (root / "_plugins" / name).write_text(text, encoding="utf-8")
    return root


def _plan(root):
    return polyglot._plan(root, 4000)


def test_plugin_output_dir_is_excluded_with_existing_excludes_kept(tmp_path):
    plan = _plan(_repo(tmp_path))
    assert plan["framework"] == "jekyll"
    assert plan["docker_run"] == "bundle exec jekyll serve --host 0.0.0.0 --port 4000 --config _config.yml,/tmp/rr_jekyll_exclude.yml"
    assert plan["run"] == "bundle exec jekyll serve --host 0.0.0.0 --port 4000"  # yerel yol degismez
    assert "printf 'exclude: [bin, Gemfile, api]\\n' > /tmp/rr_jekyll_exclude.yml" in plan["docker_pre"]
    assert "Fix #265" in plan["note"]
    assert "calendar" not in plan["docker_pre"]  # eklenti 'calendar' yazmiyor


def test_two_generated_dirs_and_no_config_exclude(tmp_path):
    cal = {"gen.rb": PLUGIN_W, "cal.rb": "CALENDAR_DIR = 'calendar'.freeze\nFileUtils.mkdir_p(CALENDAR_DIR)\n"}
    plan = _plan(_repo(tmp_path, cfg="title: x\n", plugins=cal))
    assert "exclude: [api, calendar]" in plan["docker_pre"]


def test_container_command_carries_config_and_repo_untouched(tmp_path, monkeypatch):
    _repo(tmp_path)
    before = sorted(p.name for p in tmp_path.iterdir())
    monkeypatch.setattr(polyglot.shutil, "which", lambda n: "/usr/bin/docker" if n == "docker" else None)
    info = polyglot.analyze_polyglot(tmp_path, 4000, [], [])
    assert info.framework == "jekyll_docker"
    assert "--config _config.yml,/tmp/rr_jekyll_exclude.yml" in info.run_command
    assert info.run_command.index("printf") < info.run_command.index("bundle install")
    assert sorted(p.name for p in tmp_path.iterdir()) == before  # depoya dosya yazilmadi


def test_unaffected_jekyll_projects_are_identical(tmp_path):
    cases = {
        "gitignore_without_plugin_write": dict(plugins={"x.rb": "puts 'api'\n"}),     # yazma cagrisi yok
        "plugin_writes_other_dir": dict(plugins={"x.rb": PLUGIN_W}, ignore="_site\nout/\n"),  # dizin ignore'da degil
        "no_plugins": dict(plugins={}),
        "unrecognised_exclude_form": dict(cfg="exclude: *anchor\n"),
        "known_build_dir_only": dict(plugins={"x.rb": "File.open('_site/a','w')\n"}, ignore="_site/\n"),
    }
    for i, (name, kw) in enumerate(cases.items()):
        d = tmp_path / f"c{i}"
        d.mkdir()
        plan = _plan(_repo(d, **kw))
        assert plan["framework"] == "jekyll", name
        assert "docker_run" not in plan and "note" not in plan, name
        assert "rr_jekyll_exclude" not in plan["docker_pre"], name


def test_no_gitignore_or_config_is_unchanged(tmp_path):
    (tmp_path / "Gemfile").write_text('gem "jekyll"\n', encoding="utf-8")
    (tmp_path / "_config.yml").write_text("title: x\n", encoding="utf-8")
    plan = _plan(tmp_path)
    assert plan["framework"] == "jekyll" and "docker_run" not in plan
