"""Fix #912: Ruby kapsayicisi yinelenince gem'ler bastan kurulmaz (manyfold3d/manyfold: 3 kez 337 gem)."""
from backend.services import build_volumes


def test_gems_are_kept_between_retries_of_the_same_repo_and_image(tmp_path):
    (first,) = build_volumes.ruby_gems(tmp_path, "ruby:3.4.13")
    name, target = first.split(":")
    assert target == "/usr/local/bundle" and build_volumes.names_in(["-v", first]) == {name}
    assert build_volumes.ruby_gems(tmp_path, "ruby:3.4.13") == (first,)


def test_other_ruby_version_or_repo_gets_its_own_gems(tmp_path):
    names = {build_volumes.ruby_gems(folder, image)[0] for folder in (tmp_path, tmp_path / "b") for image in ("ruby:3.3", "ruby:3.4.13")}
    assert len(names) == 4


def test_foreign_image_with_another_gem_home_is_left_alone(tmp_path):
    assert build_volumes.ruby_gems(tmp_path, "jruby:9") == ()
