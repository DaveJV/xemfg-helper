# AppImage runtime source and relinking

The AppImage type 2 runtime 20251108 statically links libfuse 3.15.0 under the
GNU Lesser General Public License version 2.1. The full text is in
`LGPL-2.1.txt`. You may modify the runtime for your own use and reverse engineer
it to debug your modifications. The libfuse source and the patch used by the
AppImage runtime are included here.

## Extract the sources

From the directory containing the downloaded AppImage and `SHA256SUMS`, run
these commands on x86_64 Linux with Bash and GNU coreutils. Use a fresh working
directory. Extraction runs only the AppImage runtime and requires no FUSE.

```bash
sha256sum -c SHA256SUMS
image=$(realpath xemfg-helper-0.3.0-x86_64.AppImage)
chmod u+x "$image"
work=$(mktemp -d)
cd "$work"
"$image" --appimage-extract
source="$work/squashfs-root/usr/share/xemfg-helper/runtime-source"
(cd "$source" && sha256sum -c SHA256SUMS)
```

The same directory can be read with `unsquashfs` at the byte offset reported by
`"$image" --appimage-offset`. The AppImage does not need to be installed.

## Rebuild and replace the runtime

Build the toolchain in Docker. This uses a digest-pinned Alpine image and
versioned packages from Alpine's signed repositories. Only this step requires a
network connection. It installs build tools inside the container.

```bash
docker build --platform linux/amd64 --iidfile "$work/toolchain.iid" "$source"
mkdir "$work/out"
docker run --rm --platform linux/amd64 --network none \
  --mount "type=bind,src=$source,dst=/source,readonly" \
  --mount "type=bind,src=$work/out,dst=/out" \
  "$(cat "$work/toolchain.iid")" bash /source/rebuild-runtime.sh
```

To use a modified libfuse, prepare copies of the patched source. This step uses
`tar`, `patch` and `diff` on the host.

```bash
mkdir -p "$work/runtime-tree" "$work/libfuse/a"
tar -xf "$source/archives/type2-runtime-dd6cebed.tar.gz" \
  -C "$work/runtime-tree" --strip-components=1
tar -xf "$source/archives/fuse-3.15.0.tar.xz" \
  -C "$work/libfuse/a" --strip-components=1
(cd "$work/libfuse/a" && patch -p1 < "$work/runtime-tree/patches/libfuse/mount.c.diff")
cp -a "$work/libfuse/a" "$work/libfuse/b"
```

Edit the files under `"$work/libfuse/b"`. Then generate a diff and rebuild in
an empty output directory. The script applies your diff after the upstream
patch.

```bash
(cd "$work/libfuse" && { diff -ruN a b > "$work/libfuse-user.patch" || test "$?" -eq 1; })
test -s "$work/libfuse-user.patch"
mkdir "$work/modified"
docker run --rm --platform linux/amd64 --network none \
  --mount "type=bind,src=$source,dst=/source,readonly" \
  --mount "type=bind,src=$work/libfuse-user.patch,dst=/libfuse-user.patch,readonly" \
  --mount "type=bind,src=$work/modified,dst=/out" \
  "$(cat "$work/toolchain.iid")" bash /source/rebuild-runtime.sh /libfuse-user.patch
```

Reconstruct the AppImage. Use `"$work/modified/runtime-x86_64"` below if you
applied a custom patch. The script preserves the original SquashFS bytes and
refuses to overwrite a file. The reconstructed image has its own checksum.

```bash
rebuilt="$work/xemfg-helper-relinked.AppImage"
bash "$source/reconstruct-appimage.sh" "$image" "$work/out/runtime-x86_64" "$rebuilt"
sha256sum "$rebuilt"
"$rebuilt" --appimage-offset
```

The rebuild verifies the bundled files before unpacking them. It builds the
libraries from source, then runs the upstream runtime build script, including
its ELF section handling and type 2 magic. This procedure supports relinking
with a modified library. The historical upstream executable and a locally
rebuilt executable can have different bytes.

## Source provenance

The GitHub runtime asset is `runtime-x86_64` from tag `20251108`, SHA-256
`2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d`.
The archived runtime tree includes its original build scripts, license, linker
script, and libfuse patch. `SHA256SUMS` pins each archive and the build files.

| Bundled archive | Source URL |
| --- | --- |
| `type2-runtime-dd6cebed.tar.gz` | <https://codeload.github.com/AppImage/type2-runtime/tar.gz/dd6cebedcbddde9c82f89b011e8e1d40b6e43868> |
| `fuse-3.15.0.tar.xz` | <https://github.com/libfuse/libfuse/releases/download/fuse-3.15.0/fuse-3.15.0.tar.xz> |
| `squashfuse-0.5.2.tar.gz` | <https://codeload.github.com/vasi/squashfuse/tar.gz/refs/tags/0.5.2> |
| `musl-1.2.5.tar.gz` | <https://musl.libc.org/releases/musl-1.2.5.tar.gz> |
| `zstd-1.5.6.tar.gz` | <https://codeload.github.com/facebook/zstd/tar.gz/refs/tags/v1.5.6> |
| `zlib-1.3.1.tar.gz` | <https://zlib.net/fossils/zlib-1.3.1.tar.gz> |
| `mimalloc-2.1.7-linux-source.tar.gz` | <https://codeload.github.com/microsoft/mimalloc/tar.gz/refs/tags/v2.1.7> |

The upstream mimalloc archive has SHA-256
`0eed39319f139afde8515010ff59baf24de9e47ea316a315398e8027d198202d`.
The bundled copy omits the prebuilt Windows files under `bin/`
(`mimalloc-redirect{,32}.{dll,lib}` and `minject{,32}.exe`) and retains all
source and license files. It is prepared with GNU `tar --delete` and
`gzip -n -9`.

The `alpine/` directories contain the package recipes from Alpine 3.21 at the
commits below. The rebuild uses the musl and mimalloc patches and the source
releases above. It selects the secure mimalloc build, which the Alpine package
exposes as `libmimalloc.a`.

- [musl 1.2.5-r9 recipe and patches](https://github.com/alpinelinux/aports/tree/efd4d5df7be0ea48d98512671f676fc5ceb14899/main/musl)
- [zstd 1.5.6-r2 recipe](https://github.com/alpinelinux/aports/tree/5c2ddf18f193dafdd25ae7391d96c7e30766eecd/main/zstd)
- [zlib 1.3.1-r2 recipe](https://github.com/alpinelinux/aports/tree/4c2722e7ecc1c5e3ba882429044a101497121223/main/zlib)
- [mimalloc2 2.1.7-r0 recipe and patch](https://github.com/alpinelinux/aports/tree/5a1a5dc3216a69e3cd66a57ee07cb5ef01b8be39/community/mimalloc2)
