"""Fix #467: Streamlit sayfasi 200 donse de betik calismamis olabilir; betigin kendisi bir kez dogrulanir.

Streamlit betigi yalniz bir tarayici oturumu acilinca calistirir; ImportError veren uygulama da `/` icin 200 doner.
Kaynak (streamlit/streamlit 1.12.0, 1.30.0, 1.40.0, develop): `server.scriptHealthCheckEnabled` acikken
`/_stcore/script-health-check` (1.12: `/script-health-check`) betigi gecici bir oturumda calistirir
(Runtime.does_script_run_without_error): 200 `ok`; 503 `error` (betik yakalanmamis istisna atti ya da derlenmedi);
503 `timeout` (60 sn icinde bitmedi; 1.30'da st.stop() da buraya duser). Yalniz `error` basarisizliktir.

Ayar komut satiri bayragiyla degil ortam degiskeniyle verilir: tanimayan eski surum bayrakta cikar, degiskeni yok sayar.
"""
import re

import httpx

ENV_NAME = "STREAMLIT_SERVER_SCRIPT_HEALTH_CHECK_ENABLED"
PATHS = ("/_stcore/script-health-check", "/script-health-check")
REQUEST_TIMEOUT_S = 65.0   # Streamlit'in kendi siniri 60 sn (SCRIPT_RUN_CHECK_TIMEOUT)
SCRIPT_ERROR = "error"
_COMMAND = re.compile(r"\bstreamlit\s+run\b")


def is_streamlit(cmd: list[str]) -> bool:
    return bool(_COMMAND.search(" ".join(str(t).strip('"') for t in cmd).replace("streamlit.exe", "streamlit")))


def enable(cmd: list[str], env: dict[str, str]) -> list[str]:
    """Denetimi acar: yerel surecte `env` icine, `docker run` komutunda `-e` ile. Kullanicinin degeri ezilmez."""
    env.setdefault(ENV_NAME, "true")
    if cmd[:2] == ["docker", "run"] and not any(str(t).startswith(ENV_NAME) for t in cmd):
        return [*cmd[:2], "-e", f"{ENV_NAME}=true", *cmd[2:]]
    return cmd


async def script_failed(port: int) -> bool:
    """True yalniz Streamlit betigin istisna attigini soylerse; uc yoksa, sure dolarsa ya da baglanti koparsa False."""
    async with httpx.AsyncClient() as client:
        for path in PATHS:
            try:
                res = await client.get(f"http://127.0.0.1:{port}{path}", timeout=REQUEST_TIMEOUT_S)
            except httpx.HTTPError:
                return False
            if res.status_code == 503:
                return res.text.strip() == SCRIPT_ERROR
            if res.status_code == 200 and res.text.strip() == "ok":
                return False
    return False
