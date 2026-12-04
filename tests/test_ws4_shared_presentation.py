"""WS4 portable contracts: no live GPU, launcher, network, or game writes."""
from types import SimpleNamespace as NS

import pytest

from xemfg.core import artwork, choices, presenters, fsr4
from xemfg.core.fginput import DllVersion, FgEvidence, StreamlineEvidence
from xemfg.core.models import CompatReport, ForeignProxy, Game, Source, Tier
from xemfg.core.ops import apply
from xemfg.core.ops.common import OpError


def test_ws4_tui_reexports_and_operation_patch_seam(monkeypatch):
    from xemfg.tui import app
    assert app.fsr4_choices_available is choices.fsr4_choices_available
    assert app.resolve_operation_gpu is choices.resolve_operation_gpu
    assert app.short_reason is presenters.short_reason
    req = apply.Request()
    def resolve(ctx, request, game, notes):
        assert request is req
        request.gpu_hint = 'selected'
    monkeypatch.setattr(app.apply, '_resolve_gpu_hint', resolve)
    assert choices.resolve_operation_gpu(None, None, req)
    assert req.gpu_hint == 'selected'
    def cancel(*args):
        raise OpError('cancelled')
    monkeypatch.setattr(app.apply, '_resolve_gpu_hint', cancel)
    assert not choices.resolve_operation_gpu(None, None, req)


@pytest.mark.parametrize('amd,model,official,family,expected', [
    (False, 'rdna3', True, True, False), (True, None, True, True, False),
    (True, 'rdna3', True, False, True), (True, 'rdna3', False, True, True),
    (True, 'rdna3', False, False, False),
])
def test_ws4_visibility_metadata_only(monkeypatch, amd, model, official, family, expected):
    gpu = NS(amd=amd, profile=NS(model=model, cyboman='rx7000'))
    calls = []
    manifest = NS(compose=lambda versions: NS(families={'rx7000': NS(dlls=['x'])} if family else {}))
    ctx = NS(gpu_selection=lambda slot: NS(gpu=gpu), manifest=manifest,
             state=lambda exe: calls.append(('state', exe)) or 'recorded')
    monkeypatch.setattr(fsr4, 'newest_official', lambda *a, **kw: object() if official else None)
    monkeypatch.setattr(apply, 'require_exe', lambda game: 'exe')
    def versions(ctx, state, req):
        calls.append((state, req.mode))
        return {}
    monkeypatch.setattr(apply, 'target_versions', versions)
    assert choices.fsr4_choices_available(ctx, for_install=True) is expected
    if amd and model:
        assert calls == [(None, 'install')]
        calls.clear()
        assert choices.fsr4_choices_available(ctx, game=object()) is expected
        assert calls == [('state', 'exe'), ('recorded', 'swap')]
    assert not choices.fsr4_choices_available(ctx)


def test_ws4_missing_or_broken_selection_is_hidden():
    assert not choices.fsr4_choices_available(NS(gpu_selection=lambda slot: NS(gpu=None)), for_install=True)
    assert not choices.fsr4_choices_available(NS(), for_install=True)


def test_ws4_presenters_use_literal_evidence(tmp_path):
    game = Game('test', '[Game]', Source.PATH, tmp_path, exe=tmp_path / 'bin' / 'game.exe', exe_reason='chosen by scan')
    report = CompatReport(Tier.DLSSG_ONLY, None, reasons=['observed'], warnings=['[warning]'],
                          flags=['flag'], inputs=['dlssg'], graphics_api=['d3d12', 'vulkan'],
                          anti_cheat=['example'], foreign_proxies=[ForeignProxy('dxgi.dll', 'unknown')],
                          evidence=FgEvidence(streamline=StreamlineEvidence((DllVersion('sl.interposer.dll', None, 'sl.interposer.dll'),))))
    lines = presenters.evidence_lines(game, report)
    assert 'Tier: DLSS FG only' in lines
    assert 'Warning: [warning]' in lines
    assert 'Streamline SDK: unknown version' in lines
    assert 'Foreign proxy: dxgi.dll (unknown)' in lines
    assert presenters.api_label(report) == 'd3d12, vulkan'
    assert presenters.exe_label(game) == str(game.exe.relative_to(tmp_path))
    lines.clear()
    assert presenters.evidence_lines(game, report)
    assert presenters.short_reason(report) == report.tier.label
    assert presenters.api_label(CompatReport(Tier.UNKNOWN, None)) == 'Unknown'
    game.exe = None
    assert presenters.exe_label(game) == 'Not found'
    game.exe_candidates = [tmp_path / 'a.exe']
    assert presenters.exe_label(game) == 'Not selected'


@pytest.mark.parametrize('kind,stem', [('capsule', 'library_600x900'), ('header', 'header'), ('hero', 'library_hero')])
def test_ws4_art_flat_and_hash_cache(tmp_path, kind, stem):
    cache = tmp_path / 'appcache/librarycache'
    nested = cache / '123' / 'hash' / (stem + '.png')
    nested.parent.mkdir(parents=True)
    nested.write_bytes(b'art')
    assert artwork.steam_art(tmp_path, '123', kind) == nested.resolve()
    flat = cache / ('123_' + stem + '.jpg')
    flat.write_bytes(b'flat')
    assert artwork.steam_art(tmp_path, '123', kind) == flat.resolve()
    assert flat.read_bytes() == b'flat'


def test_ws4_art_invalid_missing_bounded_and_oversize(tmp_path, monkeypatch):
    for appid in ('../1', '1/2', '', '１２３', '1' * 21):
        assert artwork.steam_art(tmp_path, appid, 'header') is None
    assert artwork.steam_art(tmp_path, '123', 'invalid') is None
    assert artwork.steam_art(tmp_path, '123', 'header') is None
    cache = tmp_path / 'appcache/librarycache'
    cache.mkdir(parents=True)
    flat = cache / '123_header.jpg'
    flat.write_bytes(b'oversized')
    monkeypatch.setattr(artwork, 'MAX_BYTES', 2)
    assert artwork.steam_art(tmp_path, '123', 'header') is None
    folder = cache / '123/hash'
    folder.mkdir(parents=True)
    (folder / 'header.png').write_bytes(b'a')
    monkeypatch.setattr(artwork, 'MAX_ENTRIES', 0)
    assert artwork.steam_art(tmp_path, '123', 'header') is None

@pytest.mark.parametrize('reason,label', [('anti-cheat found', '✗ anti-cheat'), ('32-bit PE', '✗ 32-bit exe'), ('no D3D12 imports', '✗ no DX12'), ('nothing', '✗ nothing to hook')])
def test_ws4_short_reason_preserves_tui_labels(reason, label):
    assert presenters.short_reason(CompatReport(Tier.INCOMPATIBLE, None, reasons=[reason])) == label


def test_ws4_art_does_not_search_deep_or_read_image_bytes(tmp_path, monkeypatch):
    nested = tmp_path / 'appcache/librarycache/123/hash/deeper/header.jpg'
    nested.parent.mkdir(parents=True)
    nested.write_bytes(b'image')
    def forbidden(*args, **kwargs):
        raise AssertionError('image data must not be read')
    monkeypatch.setattr(type(tmp_path), 'read_bytes', forbidden)
    assert artwork.steam_art(tmp_path, '123', 'header') is None
    direct = nested.parent.parent / 'header.jpg'
    direct.write_bytes(b'image')
    assert artwork.steam_art(tmp_path, '123', 'header') == direct.resolve()
