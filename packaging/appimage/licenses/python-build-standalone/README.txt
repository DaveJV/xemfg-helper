These are the dependency license texts published by python-build-standalone for
the pinned CPython build. They are retained because the stripped install-only
archive ships the interpreter and its statically built dependencies but only
the Python license file.

Upstream release: 20261124
Upstream commit: 48d61fcd7d85d7013b95576f62f779008c316a63
Source: https://github.com/astral-sh/python-build-standalone/tree/20261124

The archive used by the build is
cpython-3.12.16+20261124-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz.
The dependency notices match the files in python/licenses from the matching
x86_64-unknown-linux-gnu pgo+lto full archive. Its PYTHON.json lists the
extension dependencies, including libedit for readline and Berkeley DB for
_dbm. The AppImage omits the unused _dbm extension and retains the upstream
notice set. The CPython license is also copied from the installed runtime as
python-<version>-LICENSE.txt.
