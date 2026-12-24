"""Compose servis ayrintilari: yan servis ve kapsayicidaki uygulama compose'un verdigi ortami birebir gorsun.

Fix #483: `command`/`entrypoint` icinde `$$` -> `$` ve `${VAR}` cozulur (ku-bbs redis: `--requirepass "$$REDIS_PASSWORD"` kabukta
surec numarasina donusuyordu); `entrypoint:` artik yok sayilmaz (safe-client-gateway: sertifikayi entrypoint kopyalar).
"""
import re
import shlex
_REF = re.compile(r"\$\$|\$\{([A-Za-z_]\w*)(?:(:?)-([^}$]*)|:?\?[^}]*)?\}|\$([A-Za-z_]\w*)")


def interpolate(text: str, variables: dict[str, str]) -> str:
    """Compose kurali: `$$` -> `$`; `${VAR}`/`$VAR` repo degerinden, yoksa varsayilani, o da yoksa bos."""
    def sub(m: re.Match) -> str:
        if m.group(0) == "$$":
            return "$"
        value = variables.get(m.group(1) or m.group(4))
        if m.group(2) == ":" and not value:
            value = None
        return value if value is not None else (m.group(3) or "")
    return _REF.sub(sub, str(text))


def split_command(cmd: str) -> list[str]:
    """Fix #349: a compose `command:` string is split into words the way the shell/compose does, so quotes group and are
    removed (`--console-address ":8900"` -> `:8900`). Unbalanced quotes -> plain whitespace split."""
    try:
        return shlex.split(cmd)
    except ValueError:
        return cmd.split()


def words(value, variables: dict[str, str]) -> list[str]:
    """Compose `command`/`entrypoint` (liste ya da metin) -> cozulmus kelimeler (Fix #483)."""
    if isinstance(value, str):
        value = split_command(value)
    return [interpolate(w, variables) for w in value] if isinstance(value, list) else []
