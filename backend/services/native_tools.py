"""Fix #468: yerel derleme araclari icin ortam varsayilanlari."""
import os
import shutil


def build_env(env: dict[str, str]) -> dict[str, str]:
    """Windows'ta NASM yoksa aws-lc-sys'in kendi paketindeki hazir nesneleri kullanmasi istenir.

    django-bolt: `NASM command not found! Build cannot continue.` (aws-lc-sys 0.47.0 builder/nasm_builder.rs). Ayni
    kaynak `AWS_LC_SYS_PREBUILT_NASM=1` ile crate icindeki `prebuilt-nasm` nesnelerine gecer (Windows x86_64).
    NASM kuruluysa ya da degisken zaten tanimliysa hicbir sey degismez."""
    if os.name != "nt" or shutil.which("nasm"):
        return env
    return {"AWS_LC_SYS_PREBUILT_NASM": "1", **env}
