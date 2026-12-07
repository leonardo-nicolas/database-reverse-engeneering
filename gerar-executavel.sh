#!/bin/sh
# POSIX sh: invocável a partir de bash, zsh ou fish (./gerar-executavel.sh).
set -eu
ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)
STAGE=''
BUILD_ROOT=''
TMP_BASE=''
REUSE_VENV=0
OUT=''
LOG=''
LOG_PIPE=''
TEE_PID=''
exec 3>&1 4>&2
EMOJI=1
case "${DBRE_NO_EMOJI-${SDRE_NO_EMOJI-0}}:${TERM:-}" in 1:*|*:dumb) EMOJI=0;; esac
[ -t 1 ] || EMOJI=0
while [ "$#" -gt 0 ]; do
    case "$1" in
        --no-emoji) EMOJI=0;;
        --reuse-venv) REUSE_VENV=1;;
        *) printf '%s
' 'Uso: gerar-executavel.sh [--no-emoji] [--reuse-venv]' >&2; exit 2;;
    esac
    shift
done
step() { if [ "$EMOJI" -eq 1 ]; then printf '%s %s\n' "$1" "$2"; else printf '[BUILD] %s\n' "$2"; fi; }
fail() { printf '[ERRO] %s\n' "$*" >&2; exit 1; }
cleanup() {
    status=$?
    trap - EXIT HUP INT TERM
    case "$BUILD_ROOT" in
        "$TMP_BASE"/dbre-build.*) rm -rf -- "$BUILD_ROOT" || printf '%s\n' 'Staging descartável retido.' >&2;;
    esac
    if [ "$status" -ne 0 ]; then
        [ -z "$OUT" ] || printf 'Saída possivelmente incompleta (não distribuir): %s\n' "$OUT" >&2
        printf '%s\n' 'Build interrompido. Consulte BUILD-README.md e a saída acima.' >&2
    fi
    printf 'Código final do build: %s\n' "$status"
    [ -z "$LOG" ] || printf 'Log completo: %s\n' "$LOG"
    # Fecha FIFO, aguarda tee e só então volta ao terminal para a pausa.
    exec 1>&3 2>&4
    if [ -n "$TEE_PID" ]; then
        if ! wait "$TEE_PID"; then printf '%s\n' '[AVISO] Falha na gravação do log.' >&2; [ "$status" -ne 0 ] || status=1; fi
    fi
    [ -z "$LOG_PIPE" ] || rm -rf -- "$LOG_PIPE"
    if [ "${DBRE_NO_PAUSE-${SDRE_NO_PAUSE-0}}" != 1 ] && [ -t 0 ]; then
        printf '%s' 'Pressione Enter para fechar... '
        IFS= read -r _ || true
    fi
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

# Mesmo diretório padrão do SQLite; configuração XDG também vale no macOS.
case "$(uname -s)" in
    Darwin) DEFAULT_DATA="$HOME/Library/Application Support";;
    *) DEFAULT_DATA="$HOME/.config";;
esac
DATA_BASE=$(printf '%s' "${XDG_CONFIG_HOME:-}" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')
DATA_BASE=${DATA_BASE:-$DEFAULT_DATA}
LOG_DIR="${DBRE_BUILD_LOG_DIR:-$DATA_BASE/AssistenteEngenhariaReversa/PosInstalacao}"
mkdir -p "$LOG_DIR" || fail "Não foi possível criar $LOG_DIR"
# FIFO + tee preservam status dos comandos e registram stdout e stderr ao vivo.
OLD_UMASK=$(umask)
umask 077
LOG=$(mktemp "$LOG_DIR/build-$(uname -s)-$(date +%Y%m%d-%H%M%S).XXXXXXXX")
TMP_BASE=$(CDPATH='' cd -- "${TMPDIR:-/tmp}" && pwd -P)
LOG_PIPE=$(mktemp -d "$TMP_BASE/dbre-log.XXXXXXXX")
mkfifo "$LOG_PIPE/output"
umask "$OLD_UMASK"
tee -a "$LOG" < "$LOG_PIPE/output" >&3 &
TEE_PID=$!
exec > "$LOG_PIPE/output" 2>&1
printf 'Log: %s\n' "$LOG"
[ "$#" -eq 0 ] || fail 'Uso: gerar-executavel.sh [--no-emoji] [--reuse-venv]'

# Não altera a configuração permanente do terminal ou do sistema.
setup_utf8() {
    command -v locale >/dev/null 2>&1 || return 1
    case "$(locale charmap 2>/dev/null || true)" in UTF-8|UTF8) return 0;; esac
    # Testa a disponibilidade real, sem assumir que C.UTF-8 existe no macOS.
    for candidate in C.UTF-8 C.utf8 en_US.UTF-8 en_US.utf8 pt_BR.UTF-8 UTF-8 $(locale -a 2>/dev/null | grep -i 'utf-\{0,1\}8' || true); do
        case "$(LC_ALL="$candidate" LANG="$candidate" locale charmap 2>/dev/null || true)" in
            UTF-8|UTF8) export LC_ALL="$candidate" LANG="$candidate"; return 0;;
        esac
    done
    return 1
}
if ! setup_utf8; then EMOJI=0; printf '%s\n' '[AVISO] Locale UTF-8 indisponível; Python continua em UTF-8.' >&2; fi
export PYTHONUTF8=1 PYTHONIOENCODING=utf-8 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 UV_NO_CACHE=1 FLUTTER_SUPPRESS_ANALYTICS=true DART_SUPPRESS_ANALYTICS=true
unset PYTHONHOME PYTHONPATH PYTHONPYCACHEPREFIX

case "$(uname -s)" in Linux) PLATFORM=linux;; Darwin) PLATFORM=macos;; *) fail 'Sistema não suportado (use o PowerShell no Windows).';; esac
PARENT=$(ps -p "${PPID:-0}" -o comm= 2>/dev/null | sed 's/^[[:space:]]*//;s/[[:space:]]*$//' || true)
case "${PARENT##*/}" in bash|-bash|zsh|-zsh|fish|-fish|sh|-sh|dash|ksh|pwsh) CALLER=${PARENT##*/};; *) CALLER=${SHELL:-desconhecido}; CALLER=${CALLER##*/};; esac
# SHELL pode ser apenas o shell de login; não é prova de qual terminal gráfico está em uso.
step '🌐' "Sistema: $PLATFORM | shell de origem (detectado/estimado): $CALLER | execução POSIX sh | UTF-8"
for item in app.py pyproject.toml requirements.txt dbre assets scripts/auditar_publicacao.py; do [ -e "$ROOT/$item" ] || fail "Item obrigatório ausente: $item"; done

probe='import sys,struct; assert sys.implementation.name == "cpython" and sys.version_info[:2] >= (3,14) and sys.version_info.releaselevel == "final" and struct.calcsize("P") == 8; print(sys._base_executable)'
baseprobe='import sys,struct; assert sys.prefix == sys.base_prefix and sys.implementation.name == "cpython" and sys.version_info[:2] >= (3,14) and sys.version_info.releaselevel == "final" and struct.calcsize("P") == 8; print(sys.executable)'
find_python() {
    for candidate in "$@"; do
        command -v "$candidate" >/dev/null 2>&1 || continue
        base=$("$candidate" -I -X utf8 -c "$probe" 2>/dev/null) || continue
        [ -f "$base" ] && [ -x "$base" ] || continue
        verified=$("$base" -I -X utf8 -c "$baseprobe" 2>/dev/null) || continue
        printf '%s\n' "$verified"
        return 0
    done
    return 1
}
BUILD_PYTHON="${DBRE_PYTHON-${SDRE_PYTHON-}}"
if [ -n "$BUILD_PYTHON" ]; then
    PYTHON=$(find_python "$BUILD_PYTHON") || fail 'DBRE_PYTHON não aponta para CPython estável 3.14+ de 64 bits.'
else
    PYTHON=$(find_python python3.14 python3 python) || fail 'Instale CPython estável 3.14+ de 64 bits (python.org) ou defina DBRE_PYTHON.'
fi
case "$("$PYTHON" -I -X utf8 -c 'import platform; print(platform.machine().lower())')" in x86_64|amd64|x64) ARCH=x64;; arm64|aarch64) ARCH=arm64;; *) fail 'Arquitetura Python não suportada.';; esac
step '🐍' "Python base: $PYTHON ($ARCH)"
"$PYTHON" -I --version
if [ "$PLATFORM" = macos ]; then command -v xcodebuild >/dev/null 2>&1 || fail 'Instale o Xcode completo.'; xcodebuild -version; fi

BUILD_ROOT=$(mktemp -d "$TMP_BASE/dbre-build.XXXXXXXX")
STAGE="$BUILD_ROOT/app"
mkdir "$STAGE"
AUDIT="$ROOT/scripts/auditar_publicacao.py"
"$PYTHON" -I -X utf8 "$AUDIT" --root "$ROOT" --prepare "$STAGE"
if [ "$REUSE_VENV" -eq 1 ]; then
    VENV="$ROOT/.venv"
else
    VENV="$BUILD_ROOT/venv"
    "$PYTHON" -I -m venv "$VENV"
fi
VPY="$VENV/bin/python"
FLET="$VENV/bin/flet"
export VIRTUAL_ENV="$VENV" PATH="$VENV/bin:$PATH"
if [ "$REUSE_VENV" -eq 0 ]; then
    step '📦' 'Instalando dependências e Flet CLI no ambiente descartável.'
    "$VPY" -m pip install --no-cache-dir --upgrade pip setuptools wheel
    "$VPY" -m pip install --no-cache-dir -r "$ROOT/requirements.txt" 'flet[cli]>=1.0,<1.2'
fi
[ -x "$FLET" ] || fail 'Flet CLI ausente no ambiente de build.'
"$VPY" -I -c "$probe"
"$VPY" -m pip check
"$VPY" -c "import flet, sqlcipher3.dbapi2, keyring, cryptography, requests, packaging, xlsxwriter, odf; print('Imports do nucleo OK')"
TARGET="$ROOT/dist/$PLATFORM-$ARCH"
mkdir -p "$TARGET"
# Saída inédita: não remove builds anteriores.
OUT="$TARGET/$(date +%Y%m%d-%H%M%S)-${BUILD_ROOT##*.}"
[ ! -e "$OUT" ] || fail "Diretório de saída já existe: $OUT"
set -- build "$PLATFORM" "$STAGE" --output "$OUT" --artifact database_reverse_engineering --module-name app.py --no-compile-app --no-compile-packages --project dbre --bundle-id org.dbre.assistant --company DBRE --python-version 3.14 --include pyproject.toml --no-rich-output --yes
if [ "$PLATFORM" = macos ]; then
    MAC_ARCH=$ARCH; [ "$ARCH" != x64 ] || MAC_ARCH=x86_64
    set -- "$@" --arch "$MAC_ARCH"
fi
step '🚀' "Build nativo Flet: $PLATFORM / $ARCH / runtime 3.14"
(cd "$STAGE" && "$FLET" "$@")
if [ "$PLATFORM" = linux ]; then
    ARTIFACT="$OUT/database_reverse_engineering"
    [ -f "$ARTIFACT" ] || fail "Executável ausente: $ARTIFACT"
    chmod +x "$ARTIFACT"
    [ -x "$ARTIFACT" ] || fail 'Não foi possível tornar o executável executável.'
else
    ARTIFACT="$OUT/database_reverse_engineering.app"
    [ -d "$ARTIFACT" ] || fail "Bundle ausente: $ARTIFACT"
    "$VPY" -I - "$ARTIFACT" <<'PY'
import plistlib, sys
from pathlib import Path
p = Path(sys.argv[1]) / 'Contents'
with (p / 'Info.plist').open('rb') as f:
    name = plistlib.load(f)['CFBundleExecutable']
exe = p / 'MacOS' / name
assert exe.is_file(), f'Executavel ausente: {exe}'
print(exe)
PY
fi
"$VPY" -I -X utf8 "$AUDIT" --root "$OUT" --mode payload --finalize-payload
step '✅' "Build concluído: $ARTIFACT"
step '📁' "Artefato de homologacao (nao publicar sem nova auditoria de licencas): $OUT"
