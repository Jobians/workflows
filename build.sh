#!/data/data/com.termux/files/usr/bin/sh
# Builds usbserial-proot next to this script
set -e
D=$(cd "$(dirname "$0")" && pwd)
pkg install -y git clang make python libtalloc proot termux-api

rm -rf "$D/proot-src"
git clone --depth 1 https://github.com/termux/proot "$D/proot-src"
mkdir -p "$D/proot-src/src/extension/fake_serial"
cp "$D/fake_serial.c" "$D/proot-src/src/extension/fake_serial/"

cd "$D/proot-src/src"
python - <<'PY'
import re

def patch(path, pattern, repl):
    text = open(path).read()
    text, count = re.subn(pattern, repl, text, count=1, flags=re.M)
    if not count:
        raise SystemExit("cannot patch " + path + ": PRoot source changed")
    open(path, "w").write(text)

patch("GNUmakefile", r"^([ \t]*)(extension/link2symlink/link2symlink\.o)",
      r"\1extension/fake_serial/fake_serial.o \\\n\1\2")

patch("cli/cli.c", r"^([ \t]*)(status = launch_process\()",
      r'\1if (getenv("FAKE_TTY"))\n'
      r'\1\tinitialize_extension(tracee, fake_serial_callback, NULL);\n\1\2')

patch("cli/cli.c", r'^(#include ".*\n)',
      r'\1#include "extension/extension.h"\n'
      r'extern int fake_serial_callback(Extension *, ExtensionEvent, intptr_t, intptr_t);\n')
PY
sed -i "s|P_tmpdir|\"$PREFIX/tmp\"|g" path/temp.c
CPPFLAGS="-DARG_MAX=131072" make proot
cp proot "$D/usbserial-proot"
echo "Built $D/usbserial-proot"
