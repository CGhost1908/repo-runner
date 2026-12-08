from backend.services.detector import StackDetector
from backend.services.detector_native import native_signal


def _cpp_repo(tmp_path, source, build="g++ -mwindows src\*.cpp -o App.exe"):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.cpp").write_text(source, encoding="utf-8")
    (tmp_path / "build.bat").write_text(build, encoding="utf-8")
    return tmp_path


def test_win32_desktop_app_is_out_of_scope(tmp_path):
    repo = _cpp_repo(tmp_path, "#include <windows.h>\nint WINAPI wWinMain() { return 0; }")
    info = StackDetector().analyze(repo, port=8000)
    assert info.framework == "desktop" and info.run_command is None


def test_plain_cpp_program_is_native(tmp_path):
    repo = _cpp_repo(tmp_path, "int main() { return 0; }", build="g++ src/main.cpp")
    assert native_signal(repo)[0] == "native"


def test_cpp_http_server_is_not_ruled_out(tmp_path):
    repo = _cpp_repo(tmp_path, '#include "httplib.h"\nint main() {}', build="g++ src/main.cpp")
    assert native_signal(repo) is None


def test_repo_with_other_ecosystem_is_left_alone(tmp_path):
    repo = _cpp_repo(tmp_path, "#include <windows.h>")
    (repo / "package.json").write_text("{}", encoding="utf-8")
    assert native_signal(repo) is None
