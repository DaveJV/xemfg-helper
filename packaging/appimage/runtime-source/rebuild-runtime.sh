#!/usr/bin/env bash
# Run inside the disposable x86_64 build container as specified in README.md.
set -euo pipefail
umask 022
export LC_ALL=C TZ=UTC
source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
cd "$source_dir"
sha256sum -c SHA256SUMS

if [ -e /out/runtime-x86_64 ] || [ -L /out/runtime-x86_64 ]; then
    printf 'Output already exists: /out/runtime-x86_64\n' >&2
    exit 1
fi

work=$(mktemp -d)
candidate=
cleanup() {
    rm -rf -- "$work"
    if [ -n "$candidate" ]; then
        rm -f -- "$candidate"
    fi
}
trap cleanup EXIT
export HOME="$work/home"
export XDG_CACHE_HOME="$work/cache"
export XDG_CONFIG_HOME="$work/config"
export XDG_DATA_HOME="$work/data"
export XDG_STATE_HOME="$work/state"
export XDG_RUNTIME_DIR="$work/xdg-runtime"
mkdir -m 700 "$work/runtime" "$HOME" "$XDG_CACHE_HOME" "$XDG_CONFIG_HOME" \
    "$XDG_DATA_HOME" "$XDG_STATE_HOME" "$XDG_RUNTIME_DIR"
tar -xf archives/type2-runtime-dd6cebed.tar.gz -C "$work/runtime" --strip-components=1
for archive in fuse-3.15.0.tar.xz squashfuse-0.5.2.tar.gz musl-1.2.5.tar.gz \
    zstd-1.5.6.tar.gz zlib-1.3.1.tar.gz mimalloc-2.1.7-linux-source.tar.gz; do
    tar -xf "archives/$archive" -C "$work"
done

jobs=$(nproc)
cd "$work/musl-1.2.5"
# Apply the v3.21 package patches to the static C library used for the relink.
for name in handle-aux-at_base isatty-glibc-align ldso-fix-non-functional-fix-to-early-dynamic-PAGE_SI \
    loongarch64-Add-lsx-and-lasx-vector-structure-defini loongarch64-add-TLSDESC-support \
    loongarch64-add-fpu-and-simd-context-to-signal.h loongarch64-add-bits-hwcap.h CVE-2025-26519; do
    patch -p1 < "$source_dir/alpine/musl/$name.patch"
done
./configure --prefix=/usr --enable-debug --disable-shared
make -j"$jobs"
# Replace only static link inputs in this disposable container.
make DESTDIR="$work/musl-install" install
install -m 644 "$work/musl-install/usr/lib/"{libc.a,rcrt1.o,crti.o,crtn.o} /usr/lib/

cd "$work/zlib-1.3.1"
./configure --static --prefix=/usr
make -j"$jobs"
make install

cd "$work/zstd-1.5.6"
meson setup build-static build/meson --prefix=/usr --default-library=static \
    -Db_ndebug=true -Dbin_programs=false -Dbacktrace=disabled \
    -Dmulti_thread=enabled -Dlz4=disabled -Dlzma=disabled -Dzlib=disabled
meson compile -C build-static -j "$jobs"
meson install -C build-static --no-rebuild

cd "$work/mimalloc-2.1.7"
patch -p1 < "$source_dir/alpine/mimalloc2/cmake-add-insecure-suffix.patch"
CFLAGS="-D__USE_ISOC11" cmake -S . -B build \
    -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/usr -DMI_SECURE=ON \
    -DMI_INSTALL_TOPLEVEL=ON -DMI_BUILD_SHARED=OFF -DMI_BUILD_OBJECT=OFF -DMI_BUILD_TESTS=OFF
cmake --build build --parallel "$jobs"
cmake --install build
ln -s libmimalloc-secure.a /usr/lib/libmimalloc.a

cd "$work/fuse-3.15.0"
patch -p1 < "$work/runtime/patches/libfuse/mount.c.diff"
# An optional custom diff is applied to libfuse after the upstream runtime patch.
if [ "$#" -gt 0 ]; then
    patch -p1 < "$1"
fi
meson setup build --prefix=/usr --default-library=static \
    -Dutils=false -Dexamples=false -Dtests=false -Duseroot=false
meson compile -C build -j "$jobs"
meson install -C build --no-rebuild

cd "$work/squashfuse-0.5.2"
export CFLAGS="-ffunction-sections -fdata-sections -Os"
./autogen.sh
./configure LDFLAGS="-static"
make -j"$jobs"
make install
install -m 644 ./*.h /usr/local/include/squashfuse
unset CFLAGS

cd "$work/runtime"
printf '%s\n' 'https://github.com/AppImage/type2-runtime/commit/dd6cebe' > src/runtime/version
bash scripts/build-runtime.sh
candidate=$(mktemp /out/.runtime-x86_64.XXXXXX)
install -m 755 out/runtime-x86_64 "$candidate"
ln -T -- "$candidate" /out/runtime-x86_64
