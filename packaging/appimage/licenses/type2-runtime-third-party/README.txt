AppImage type 2 runtime 20251108, commit dd6cebedcbddde9c82f89b011e8e1d40b6e43868
https://github.com/AppImage/type2-runtime/releases/tag/20251108

The tagged build recipe links libfuse 3.15.0 with a local mount.c patch and
squashfuse 0.5.2. Its Alpine build also links musl, zstd, zlib and mimalloc.
The release's x86_64 debug asset has the same GNU build ID as the shipped
runtime. It identifies musl 1.2.5 by source path and identifies the version
functions in the stripped runtime for zstd 1.5.6, zlib 1.3.1 and mimalloc 2.1.7.

License texts from the identified upstream versions:

  libfuse 3.15.0 (LGPL-2.1 for the linked library)
    https://github.com/libfuse/libfuse/tree/fuse-3.15.0
    https://github.com/AppImage/type2-runtime/blob/20251108/patches/libfuse/mount.c.diff
  squashfuse 0.5.2
    https://github.com/vasi/squashfuse/tree/0.5.2
  musl 1.2.5
    https://musl.libc.org/releases/musl-1.2.5.tar.gz
  zstd 1.5.6 (BSD license option)
    https://github.com/facebook/zstd/tree/v1.5.6
  zlib 1.3.1
    https://github.com/madler/zlib/tree/v1.3.1
  mimalloc 2.1.7
    https://github.com/microsoft/mimalloc/tree/v2.1.7

Run the AppImage with --appimage-extract to read the patched libfuse source,
runtime and dependency sources, and the build and relinking instructions in
squashfs-root/usr/share/xemfg-helper/runtime-source/. See README.md and
LGPL-2.1.txt in that directory.
