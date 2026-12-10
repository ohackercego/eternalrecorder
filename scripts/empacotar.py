"""Empacota o Eternal Recorder num ZIP portátil.

## O que faz

1. Confere que o runtime Python embarcado existe (`python-embed/`).
2. Instala as dependências em `python-embed/Lib/site-packages`.
3. Copia código, locales e config.
4. Gera `dist/Eternal Recorder 2.1.zip`.

## Por que ZIP e não instalador

O app é portátil por escolha: extrai e roda, sem registro, sem admin, sem
desinstalador. Um instalador só acrescentaria passos.

## Uso

    python scripts/empacotar.py
    python scripts/empacotar.py --sem-deps     # não reinstala dependências

Requer o Python embeddable em `python-embed/`. Se não existir, o script baixa
(Windows 64 bits, mesma versão do Python que você está rodando).
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
EMBED = RAIZ / "python-embed"
DIST = RAIZ / "dist"
# a versão vem do arquivo VERSION — antes era hardcoded e o ZIP saía com o
# número errado enquanto o app já era outro.
def _ler_versao() -> str:
    try:
        v = (RAIZ / "VERSION").read_text(encoding="utf-8").strip()
        return v or "0.0.0"
    except Exception:
        return "0.0.0"


VERSAO = _ler_versao()
NOME_ZIP = f"Eternal Recorder {VERSAO}.zip"

# o que entra no ZIP (enxuto: código + locales + config — docs e
# requirements NÃO vão; o usuário pediu zip limpo)
INCLUIR = [
    "launcher.py",
    "config.ini",
    "README.md",
    "LICENSE",
    "VERSION",
    "engine",
    "ui",
]
EXCLUIR_PADROES = ("__pycache__", "*.pyc", ".git", ".venv", "dist", "teste*",
                   ".venv-cx")

# A pasta do PyInstaller que vai junto no ZIP. PEDIDO DO USUÁRIO: o release tem
# que trazer executáveis prontos — ZIP sem .exe obriga quem baixa a ter Python.
#
# MUDANÇA 2.4.0: era cx_Freeze. O exe do cx_Freeze saía quebrado com
#   "cx_Freeze: Python error in main script (traceback unavailable)
#    Exception: No module named 're'"
# porque o `library.zip` era gerado com 184 entradas e ZERO módulos da stdlib
# (nem re, nem json, nem traceback, nem encodings). O PyInstaller embute a
# stdlib no bootstrap, então esse modo de falha não existe.
PASTA_PYI = "dist_pyi"
PASTA_PYI_FOLDER = "Eternal Recorder"          # onedir
EXE_PYI_UNICO = "Eternal Recorder (portatil).exe"  # onefile

PY_URL = ("https://www.python.org/ftp/python/{v}/"
          "python-{v}-embed-amd64.zip")


def log(msg: str) -> None:
    print(f"[empacotar] {msg}", flush=True)


def garantir_runtime() -> None:
    """Garante o Python embeddable e o site-packages."""
    exe = EMBED / "python.exe"
    if exe.exists():
        log(f"runtime presente: {exe}")
    else:
        v = f"{sys.version_info.major}.{sys.version_info.minor}." \
            f"{sys.version_info.micro}"
        url = PY_URL.format(v=v)
        log(f"baixando {url}")
        EMBED.mkdir(parents=True, exist_ok=True)
        tmp = EMBED.parent / "_python_embed.zip"
        urllib.request.urlretrieve(url, tmp)
        with zipfile.ZipFile(tmp) as z:
            z.extractall(EMBED)
        tmp.unlink()
        # o ._pth restrito só enxerga Lib/site-packages; libera a pasta Lib
        for pth in EMBED.glob("python*._pth"):
            txt = pth.read_text(encoding="utf-8")
            if "Lib\\site-packages" not in txt:
                pth.write_text(txt + "\nLib\\site-packages\n",
                               encoding="utf-8")
        log("runtime instalado")

    (EMBED / "Lib" / "site-packages").mkdir(parents=True, exist_ok=True)


def _pacotes_do_requirements() -> list[str]:
    """Nomes raiz do requirements.txt (sem versão/comentário)."""
    nomes = []
    for linha in (RAIZ / "requirements.txt").read_text(encoding="utf-8").splitlines():
        linha = linha.split("#")[0].strip()
        if linha:
            nomes.append(linha)
    return nomes


def instalar_dependencias() -> None:
    req = RAIZ / "requirements.txt"
    if not req.exists():
        log("requirements.txt ausente; pulando")
        return
    alvo = EMBED / "Lib" / "site-packages"
    alvo.mkdir(parents=True, exist_ok=True)
    log(f"instalando dependências em {alvo}")
    # o pip do sys.executable pode apontar para outro ambiente (venv de
    # build cujo pip resolve para o sistema) — para não depender disso,
    # o --target manda: os pacotes CAEM no embed de qualquer forma.
    # ── técnica à prova de mismatch de versão (o bug do 2.7.0: wheels
    # cp312 dentro do embed 3.14): 1) pip download --python-version (baixa
    # os wheels da versão CERTA, com o SSL do pip que roda); 2) extrai os
    # wheels direto no site-packages do embed (wheels são zips).
    import shutil as _sh
    exe = EMBED / "python.exe"
    # versão do embed:
    vout = subprocess.run([str(exe), "--version"],
                          capture_output=True, text=True)
    vtxt = (vout.stdout or vout.stderr or "").strip()      # "Python 3.14.7"
    versao = vtxt.split()[-1] if vtxt else ""
    pymenor = ".".join(versao.split(".")[:2]) or "3.14"

    pasta_wheels = RAIZ / f"_wheels{pymenor}"
    if pasta_wheels.exists():
        shutil.rmtree(pasta_wheels)
    log(f"baixando wheels para Python {pymenor} (pip download)")
    cmd = [sys.executable, "-m", "pip", "download",
           "-d", str(pasta_wheels),
           "--python-version", pymenor,
           "--only-binary=:all:",
           "-r", str(req)]
    r = subprocess.run(cmd, cwd=str(RAIZ))
    if r.returncode != 0:
        import shutil as _sh2
        pip_exe = _sh2.which("pip") or _sh2.which("pip3")
        if pip_exe:
            log(f"-m pip falhou; tentando {pip_exe}")
            r = subprocess.run([pip_exe, "download",
                                "-d", str(pasta_wheels),
                                "--python-version", pymenor,
                                "--only-binary=:all:",
                                "-r", str(req)], cwd=str(RAIZ))
    if r.returncode != 0:
        raise SystemExit("pip download falhou; veja o erro acima")

    # extrair cada wheel no site-packages do embed
    import zipfile as _zip
    log(f"extraindo wheels no embed ({pymenor})")
    for whl in sorted(pasta_wheels.glob("*.whl")):
        with _zip.ZipFile(whl) as z:
            z.extractall(alvo)
    log("wheels extraídos")

    # ── VERIFICAÇÃO OBRIGATÓRIA (o 2.7.0 saiu sem Pillow e ninguém viu):
    # cada pacote do requirements tem que importar dentro do embed.
    # nome do pacote pip ≠ nome do módulo (wxPython->wx, Pillow->PIL,
    # accessible-output2->accessible_output2, pywin32->win32api)
    MAPA_MODULO = {
        "Pillow": "PIL", "wxPython": "wx", "pywin32": "win32api",
        "accessible-output2": "accessible_output2",
        "platform-utils": "platform_utils",
    }
    exe = EMBED / "python.exe"
    reqs = _pacotes_do_requirements()
    falhas = []
    for pkg in reqs:
        nome = pkg.split(">=")[0].split("==")[0].strip()
        mod = MAPA_MODULO.get(nome, nome.replace("-", "_"))
        checagem = subprocess.run(
            [str(exe), "-c", f"import {mod}"],
            capture_output=True, cwd=str(RAIZ))
        if checagem.returncode != 0:
            falhas.append(f"{nome} (import {mod})")
    if falhas:
        raise SystemExit(
            "DEPENDÊNCIAS FALTANDO no runtime embarcado (o ZIP sairia "
            "quebrado): " + "; ".join(falhas))
    log(f"dependências verificadas dentro do embed: {len(reqs)} OK")


def copiar_codigo(destino: Path) -> None:
    destino.mkdir(parents=True, exist_ok=True)
    for item in INCLUIR:
        origem = RAIZ / item
        if not origem.exists():
            log(f"AVISO: {item} não existe, pulando")
            continue
        alvo = destino / item
        if origem.is_dir():
            shutil.copytree(
                origem, alvo, dirs_exist_ok=True,
                ignore=shutil.ignore_patterns(*EXCLUIR_PADROES))
        else:
            shutil.copy2(origem, alvo)
        log(f"copiado: {item}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sem-deps", action="store_true",
                    help="não reinstala as dependências")
    args = ap.parse_args()

    log(f"versão {VERSAO}")
    garantir_runtime()
    if not args.sem_deps:
        instalar_dependencias()

    # ── os executáveis do PyInstaller (obrigatórios) ──
    # gerados antes por:
    #   python -m PyInstaller eternal_recorder.spec --noconfirm \
    #       --distpath dist_pyi --workpath build_pyi
    pasta_pyi = RAIZ / PASTA_PYI
    exe_pasta = pasta_pyi / PASTA_PYI_FOLDER / "Eternal Recorder.exe"
    exe_unico = pasta_pyi / EXE_PYI_UNICO
    faltando = [str(p) for p in (exe_pasta, exe_unico) if not p.exists()]
    if faltando:
        raise SystemExit(
            "FALTAM os executáveis do PyInstaller:\n  "
            + "\n  ".join(faltando) + "\n"
            "  gere antes:  python -m PyInstaller eternal_recorder.spec "
            "--noconfirm --distpath dist_pyi --workpath build_pyi\n"
            "  (o release NÃO pode sair sem eles)")

    # ── dependências que o PyInstaller PULA EM SILÊNCIO quando não estão
    #    instaladas no ambiente do build: o hiddenimport é ignorado e o
    #    exe sobe sem o pacote. Foi assim que a 2.8.0 saiu com print de
    #    tela inteira morto (ModuleNotFoundError: No module named 'mss').
    #    Pacote Python puro NÃO vira pasta em `_internal` (entra no PYZ
    #    dentro do exe), então a prova é o TOC do build.
    _interna = pasta_pyi / PASTA_PYI_FOLDER / "_internal"

    def _empacotado(nome: str) -> bool:
        if (pasta_pyi / PASTA_PYI_FOLDER / "_internal" / nome).exists():
            return True
        for toc in (RAIZ / "build_pyi").glob("*/Analysis-*.toc"):
            try:
                if f"'{nome}'" in toc.read_text(encoding="utf-8",
                                                 errors="ignore"):
                    return True
            except OSError:
                pass
        return False

    perdidos = [nome for nome in ("mss", "PIL") if not _empacotado(nome)]
    # 81 MB de libobs/ffmpeg: se faltarem, o app abre mas NÃO grava
    if not (_interna / "pylibobs" / "_libs").is_dir():
        perdidos.append("pylibobs/_libs")
    if perdidos:
        raise SystemExit(
            "O build do PyInstaller saiu SEM: " + ", ".join(perdidos) + "\n"
            "  instale no ambiente do build e gere de novo:\n"
            "    python -m pip install " + " ".join(perdidos) + "\n"
            "  (sem isso a captura de tela quebra no executável)")

    DIST.mkdir(parents=True, exist_ok=True)

    # ── ARTEFATO 1: o EXE único, direto no dist (vai solto no release) ──
    exe_final = DIST / EXE_PYI_UNICO
    shutil.copy2(exe_unico, exe_final)
    log(f"EXE único: {exe_final.name} "
        f"({exe_final.stat().st_size / (1024 * 1024):.0f} MB)")

    # ── ARTEFATO 2: o ZIP = SÓ a pasta portátil (onedir) ──
    # PEDIDO DO USUÁRIO: nada de python-embed, docs, launcher ou vbs dentro
    # do ZIP — o ZIP é a pasta 'Eternal Recorder/' com o exe dela.
    tmp = RAIZ / "_empacotar"
    if tmp.exists():
        shutil.rmtree(tmp)
    destino_pasta = tmp / PASTA_PYI_FOLDER
    log(f"copiando onedir: {PASTA_PYI}/{PASTA_PYI_FOLDER}")
    shutil.copytree(pasta_pyi / PASTA_PYI_FOLDER, destino_pasta,
                    dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))

    zip_path = DIST / NOME_ZIP
    if zip_path.exists():
        zip_path.unlink()
    log(f"zipando {zip_path.name}")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED,
                         compresslevel=6) as z:
        for f in destino_pasta.rglob("*"):
            if f.is_file():
                z.write(f, f.relative_to(tmp))
    shutil.rmtree(tmp)

    tamanho = zip_path.stat().st_size / (1024 * 1024)
    log(f"PRONTO: {zip_path} ({tamanho:.0f} MB)")
    log(f"PRONTO: {exe_final.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
