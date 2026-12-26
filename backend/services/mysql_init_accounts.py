"""Fix #883: deponun MySQL baslangic betigi, imajin ortamdan actigi hesaplarla catismaz.

Kanit (go-eagle/eagle 76138dd): compose `MYSQL_USER: test_user` verir, `init.sql` ayni kullaniciyi `CREATE USER` ile yeniden acar
(`ERROR 1396`, MySQL kapanir, tablolar olusmaz). Ayrica `ALTER USER 'root'@'%' ... BY 'root'`, uygulamanin yerel ayarindan alinan
root parolasini (#333: 123456) geri cevirir (`Error 1045`). Yalniz kapsayicidaki kopya degisir: ortamin actigi hesaplar icin
`IF NOT EXISTS` ve ortamin parolasi. Baska kullanicilar, izinler ve tablolar aynen kalir.
"""
import re

_INIT_DIR = "/docker-entrypoint-initdb.d/"


def _accounts(env: dict[str, str]) -> dict[str, str]:
    found = {}
    for prefix in ("MYSQL", "MARIADB"):
        root, user, password = (env.get(f"{prefix}_{key}") for key in ("ROOT_PASSWORD", "USER", "PASSWORD"))
        found.update({"root": root} if root else {})
        found.update({user: password} if user and password else {})
    return found


def align(target: str, data: bytes, env: dict[str, str]) -> bytes:
    if not (target.startswith(_INIT_DIR) and target.endswith(".sql")):
        return data
    text = data.decode("latin-1")  # bayt bayt geri doner
    for user, password in _accounts(env).items():
        name = rf"['\"`]?{re.escape(user.encode('utf-8').decode('latin-1'))}['\"`]?"
        text = re.sub(rf"(?i)\b(CREATE\s+USER\s+)(?!IF\b)(?={name}\s*(?:@|IDENTIFIED\b|;))", r"\1IF NOT EXISTS ", text)
        if re.search(r"['\"\\]", password):
            continue
        value = password.encode("utf-8").decode("latin-1")
        text = re.sub(rf"(?i)((?<![\w'\"`]){name}(?:\s*@\s*['\"`]?[\w.%-]+['\"`]?)?\s+IDENTIFIED\s+(?:WITH\s+['\"`]?\w+['\"`]?\s+)?BY\s+)"
                      r"(['\"])[^'\"\n]*\2", lambda m: f"{m[1]}'{value}'", text)
    return text.encode("latin-1")
