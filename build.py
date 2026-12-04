"""Gera o programa para distribuir: dist/Handcut/ (pasta do programa) e dist/Handcut.zip.

Uso (com o ambiente virtual ativo):
    pip install -r requirements-dev.txt
    python build.py

Antes de rodar, a pasta vendor/ precisa ter os programas que vão dentro do pacote:
ffmpeg, ffprobe, deno e yt-dlp (no Windows, com ".exe").
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP_NAME = "Handcut"
SUFFIX = ".exe" if os.name == "nt" else ""
REQUIRED_TOOLS = [f"{name}{SUFFIX}" for name in ("ffmpeg", "ffprobe", "deno", "yt-dlp")]
ICON_PATH = ROOT / "handcut.ico"
MODEL_PATH = ROOT / "models" / "yolox_s.onnx"  # modelo YOLOX-s Apache-2.0 da sugestão automática (Fase 2)
MODEL_LICENSE_FILES = (ROOT / "models" / "LICENSE-YOLOX.txt", ROOT / "models" / "NOTICE")
THIRD_PARTY_NOTICES_PATH = ROOT / "THIRD_PARTY_NOTICES.txt"
LICENSES_DIR = ROOT / "licenses"
THIRD_PARTY_LICENSE_FILES = (
    THIRD_PARTY_NOTICES_PATH,
    LICENSES_DIR / "LICENSE-FFMPEG-GPLv3.txt",
    LICENSES_DIR / "LICENSE-DENO-MIT.txt",
    LICENSES_DIR / "LICENSE-YTDLP-UNLICENSE.txt",
)


def check_vendor() -> None:
    vendor = ROOT / "vendor"

    if not ICON_PATH.is_file():
        sys.exit(f"Ícone não encontrado: {ICON_PATH}")
    if not MODEL_PATH.is_file():
        sys.exit(f"Modelo YOLOX não encontrado: {MODEL_PATH}")
    missing_license = [str(p) for p in (*MODEL_LICENSE_FILES, *THIRD_PARTY_LICENSE_FILES) if not p.is_file()]
    if missing_license:
        sys.exit(
            "Faltam arquivos obrigatórios de licenças/atribuições de terceiros:\n  "
            + "\n  ".join(missing_license)
        )

    missing = [name for name in REQUIRED_TOOLS if not (vendor / name).is_file()]
    if missing:
        sys.exit(f"Faltam arquivos em {vendor}:\n  " + "\n  ".join(missing))


def stage_license_files(dist_app_dir: Path) -> None:
    """Copia avisos e licenças de terceiros para a raiz de dist/Handcut/ para acesso direto."""
    shutil.copy2(THIRD_PARTY_NOTICES_PATH, dist_app_dir / THIRD_PARTY_NOTICES_PATH.name)
    target_licenses = dist_app_dir / "licenses"
    target_licenses.mkdir(parents=True, exist_ok=True)
    for src in (*THIRD_PARTY_LICENSE_FILES[1:], *MODEL_LICENSE_FILES):
        shutil.copy2(src, target_licenses / src.name)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Empacota o Handcut com PyInstaller.")
    parser.add_argument(
        "--no-zip",
        action="store_true",
        help="Gera apenas dist/Handcut/ sem criar dist/Handcut.zip (útil quando só o instalador será gerado).",
    )
    parser.add_argument(
        "--version",
        default=None,
        help="Grava a versão do aplicativo (ex.: 1.2.0) em VERSION dentro do pacote empacotado.",
    )
    args = parser.parse_args(argv)

    check_vendor()
    for folder in ("build", "dist"):
        shutil.rmtree(ROOT / folder, ignore_errors=True)
    separator = os.pathsep  # o PyInstaller usa ";" no Windows e ":" nos outros sistemas
    command = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
        "--windowed",                      # sem janela de terminal
        "--name", APP_NAME,
        "--specpath", "build",             # mantém o arquivo .spec dentro de build/
        "--add-data", f"{ROOT / 'templates'}{separator}templates",
        "--add-data", f"{ROOT / 'static'}{separator}static",
        "--add-data", f"{ROOT / 'vendor'}{separator}vendor",
        "--add-data", f"{ROOT / 'models'}{separator}models",
        "--add-data", f"{LICENSES_DIR}{separator}licenses",
        "--add-data", f"{THIRD_PARTY_NOTICES_PATH}{separator}.",
        # O detector.py só é importado quando a pessoa pede a sugestão, então o PyInstaller não o
        # vê sozinho. O onnxruntime traz bibliotecas nativas (DLLs) que precisam ir junto.
        "--hidden-import", "detector",
        "--collect-all", "onnxruntime",
        "--icon", str(ICON_PATH),
    ]
    if args.version:
        clean_version = str(args.version).strip().lstrip("vV")
        if clean_version:
            build_dir = ROOT / "build"
            build_dir.mkdir(parents=True, exist_ok=True)
            version_file = build_dir / "VERSION"
            version_file.write_text(f"{clean_version}\n", encoding="utf-8")
            command.extend(["--add-data", f"{version_file}{separator}."])
    command.append(str(ROOT / "launcher.py"))
    subprocess.run(command, cwd=ROOT, check=True)
    stage_license_files(ROOT / "dist" / APP_NAME)
    if args.no_zip:
        print(f"\nPronto:\n  pasta: {ROOT / 'dist' / APP_NAME}")
        return
    archive = shutil.make_archive(str(ROOT / "dist" / APP_NAME), "zip", ROOT / "dist", APP_NAME)
    size = Path(archive).stat().st_size / 1024 / 1024
    print(f"\nPronto:\n  pasta: {ROOT / 'dist' / APP_NAME}\n  ZIP:   {archive} ({size:.0f} MB)")


if __name__ == "__main__":
    main()