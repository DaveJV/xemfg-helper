# Packaging fixture

These two scripts stand in for the real Windows entry points while the GUI is a
separate work package. `build.ps1 -Fixture` packages them so the spec, PE
resources, manifest, notice collection and Inno Setup script can be tested
today.

They are not the application:

* `fixture_gui.py` is built as the windowed `XeMFG.exe`. `--self-test` checks
  the bundled `xemfg/data/manifest.toml` and exits 0; `--fixture-messagebox`
  shows a message box for a manual windowed-subsystem check.
* `fixture_cli.py` is built as `xemfg-cli.exe` and only proves the shared onedir
  layout.

Fixture builds go to `dist\fixture\windows`, carry a
`FIXTURE-NOT-RELEASE.txt` marker, use a separate AppId, and are never release
candidates. The production spec refuses to run while
`src/xemfg/gui/app.py` is missing rather than falling back to this fixture.
