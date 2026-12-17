#!/bin/sh
# The C toolchain on a Mac with Apple silicon: Homebrew's GCC with its gcov,
# Homebrew's LLVM 18 with clang and Mull for mutation, and CMake, proved by
# langadapter check on a small example.
# download formula: GCC 15 with its gcov, Homebrew's gcc@15, which the part checks and does not install
# download formula: LLVM 18 with clang, Homebrew's llvm@18, which the part checks and does not install
# download checked: Mull 0.34.2 for LLVM 18, its macOS package from Mull's release, by its SHA-256
# download checked: uv 0.12.1, the aarch64-apple-darwin archive, by its SHA-256
# download pinned: CMake 4.4.4 through uv, from PyPI
set -eu

if [ "$#" -ne 3 ] || [ -z "$1" ] || [ -z "$2" ]; then
    echo "usage: sh c.macos.sh DIR PYTHON EXTENSION" >&2
    exit 2
fi
case "$(uname -m)" in
    arm64) ;;
    *) echo "langadapter toolchains c installs Apple silicon (arm64) tools on a Mac, and this machine is $(uname -m). The guide lists the steps: https://k-kammler.github.io/langadapter/guide/toolchains/" >&2
       exit 2 ;;
esac

GCC_FORMULA=gcc@15
GCC=gcc-15
LLVM_FORMULA=llvm@18
# The Command Line Tools give make, ar, nm, the linker and the system's
# headers. Homebrew gives GCC and LLVM. The part installs neither.
if ! xcode-select -p >/dev/null 2>&1; then
    echo "langadapter toolchains c needs Apple's Command Line Tools. Install them, then run it again:" >&2
    echo "xcode-select --install" >&2
    exit 1
fi
if ! command -v brew >/dev/null 2>&1; then
    echo "langadapter toolchains c needs Homebrew, as https://brew.sh installs it. Install it, then run it again." >&2
    exit 1
fi
missing=
for formula in $GCC_FORMULA $LLVM_FORMULA; do
    if ! brew list --versions "$formula" >/dev/null 2>&1; then
        missing="$missing $formula"
    fi
done
if [ -n "$missing" ]; then
    echo "langadapter toolchains c needs Homebrew formulas that are not installed. Install them, then run it again:" >&2
    echo "brew install$missing" >&2
    exit 1
fi
GCC_PATH=$(brew --prefix "$GCC_FORMULA")/bin/$GCC
CLANG_PATH=$(brew --prefix "$LLVM_FORMULA")/bin/clang

mkdir -p "$1"
DIR=$(cd "$1" && pwd)
PYTHON=$2
HERE=$DIR/c
mkdir -p "$HERE/downloads" "$HERE/uv" "$HERE/bin"
# The interpreter and uv start here, not in a directory whose files they would read.
cd "$HERE"

MULL_VERSION=0.34.2
MULL_PACKAGE=Mull-18-$MULL_VERSION-LLVM-18.1.8-macOS-aarch64-26.6.2.zip
MULL_SHA256=08b59bf1fc4916475711d962cec814b19cb4c7b1e0331ce18960278c5360df75
UV_VERSION=0.12.1
UV_ARCHIVE=uv-aarch64-apple-darwin.tar.gz
UV_SHA256=77d2906988e8074fd43f2f329ec452ebbf9b0c257ba1c66451c71de70a6baf42
CMAKE_VERSION=4.4.4

# The URL's content goes to FILE, read by the interpreter the command runs in,
# so the part needs no download program.
fetch() {
    "$PYTHON" -c 'import shutil, sys, urllib.request
with urllib.request.urlopen(sys.argv[1], timeout=60) as response, open(sys.argv[2], "wb") as out:
    shutil.copyfileobj(response, out)' "$1" "$2"
}

# FILE in the downloads directory, fetched from URL unless it is there with
# its SHA-256, and checked before anything unpacks it.
checked() {
    if ! (cd "$HERE/downloads" && echo "$3  $1" | shasum -a 256 -c --status 2>/dev/null); then
        echo "fetching $1"
        fetch "$2" "$HERE/downloads/$1"
        (cd "$HERE/downloads" && echo "$3  $1" | shasum -a 256 -c -)
    fi
}

checked "$MULL_PACKAGE" \
    "https://github.com/mull-project/mull/releases/download/$MULL_VERSION/$MULL_PACKAGE" "$MULL_SHA256"
checked "uv-$UV_VERSION-$UV_ARCHIVE" \
    "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/$UV_ARCHIVE" "$UV_SHA256"

# Mull unpacked in the layout the C adapter reads: mull-runner-18 in bin and
# its IR frontend in lib, through a directory that becomes ROOT only when the
# package unpacked. ROOT is named by its version, so another pin unpacks into
# a directory of its own.
ROOT=$HERE/mull-$MULL_VERSION-llvm-18
if [ ! -d "$ROOT" ]; then
    rm -rf "$ROOT.unpacking"
    mkdir -p "$ROOT.unpacking"
    unzip -q "$HERE/downloads/$MULL_PACKAGE" -d "$ROOT.unpacking"
    mv "$ROOT.unpacking" "$ROOT"
fi
# Homebrew's LLVM 18 puts no clang-18 on PATH, which the adapter finds
# beside Mull's runner.
ln -sf "$CLANG_PATH" "$HERE/bin/clang-18"

# CMake in a tool environment of uv's, its commands in this part's bin
# directory, which c.env puts on PATH, uv's cache below this part's directory.
tar -xzf "$HERE/downloads/uv-$UV_VERSION-$UV_ARCHIVE" -C "$HERE/uv" --strip-components=1
PATH=$HERE/bin:$PATH UV_CACHE_DIR=$HERE/cache UV_TOOL_DIR=$HERE/tools UV_TOOL_BIN_DIR=$HERE/bin \
    UV_PYTHON_DOWNLOADS=never "$HERE/uv/uv" tool install --python "$PYTHON" "cmake==$CMAKE_VERSION"

{
    echo "# The C toolchain LangAdapter installed: Mull, clang and CMake on PATH, and"
    echo "# Homebrew's GCC as the project's compiler."
    echo "export PATH=\"$ROOT/bin:$HERE/bin:\$PATH\""
    echo "export CC=\"$GCC_PATH\""
} > "$DIR/c.env"

mkdir -p "$HERE/example"
cat > "$HERE/example/calc.c" <<'EOF'
int sign(int number) {
    if (number > 0) {
        return 1;
    }
    if (number < 0) {
        return -1;
    }
    return 0;
}
EOF
cat > "$HERE/example/test_calc.c" <<'EOF'
#include "utest.h"

int sign(int number);

UTEST(sign, positive) {
    ASSERT_EQ(1, sign(3));
}

UTEST(sign, negative) {
    ASSERT_EQ(-1, sign(-2));
}

UTEST_MAIN()
EOF

. "$DIR/c.env"
"$PYTHON" -m langadapter.cli check c --example "$HERE/example"
