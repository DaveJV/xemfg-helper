# Changelog

## 0.3.1 - 2026-11-30

### Changed

- FSR4 DLL selection is shown only for a compatible AMD render GPU. NVIDIA
  and Intel installations skip the FSR4 picker and retain automatic DLL
  handling. Hybrid systems follow the selected render GPU.
- The Installed tab shows the FSR4 DLL action only when the selected game
  has compatible choices. Eligibility follows its recorded component
  releases, and invalid or unavailable manifest entries are handled safely.
- Simplified AppImage installation and TUI-first documentation, with a
  dedicated advanced CLI guide. Advanced CLI functionality is unchanged.

### Packaging

- Updated the application and Arch package version to 0.3.1. The AppImage
  packaging, pinned dependencies, and bundled runtime sources are unchanged.

## 0.3.0 - 2026-11-30

### Added

- Custom game directories. Add or remove folders with `xemfg config add-root`,
  `list-roots`, and `remove-root`, or from the Library tab. Discovery searches
  registered folders recursively, recognises common engine layouts, and keeps
  missing or inaccessible roots registered until you remove them.
- Vendor-aware frame-generation input selection. The recommendation uses the
  game's files and the physical GPU vendor, including eligible DLSS frame
  generation on NVIDIA. `xemfg fg-input set` switches an existing install, and
  the status view shows the live input, recorded choice, and recommendation.
- Release packaging for an x86_64 Linux AppImage, with `SHA256SUMS` for
  download verification.

### Changed

- Repair and health checks preserve user frame-generation settings: Dynamic
  MFG, the Dynamic MFG frame-rate target, and the FSR upscaler index. An
  explicit Dynamic MFG target is applied when requested.
- TUI and report refinements: themed panels, a details pane, fitted columns,
  full game notes, selected Library rows, a fitted FSR4 DLL picker, and clearer
  report formatting.
- Documentation restructured into dedicated installation, usage,
  compatibility, configuration, troubleshooting, and how-it-works guides, with
  updated screenshots and a primary AppImage install path.
- Faugus launch arguments convert Steam-style lines and quote environment
  values.

### Packaging

- `pyproject.toml` and `uv.lock` updated to 0.3.0.
- Arch `PKGBUILD` updated to 0.3.0 and now builds from the version tag through
  a Git source. Git validates the downloaded objects and resolves the tag, but
  the recipe does not verify a tag signature or a source-archive SHA-256.
- All runtime dependencies are declared, including `rich`.

### Limitations

Static compatibility results still cannot confirm in-game behavior. Check the
selected input, XeFG output, generated frames, and HUD in the game itself.
