"""Bounded display-target and explicit per-game INI behavior on disposable native fixtures."""
from dataclasses import replace
from types import SimpleNamespace
import pytest
from xemfg.core.config import Config
from xemfg.core.display import Display, target, resolve
from xemfg.core.ops import apply, install, uninstall, adopt
from xemfg.core import ini
from xemfg.gui import production
from xemfg.gui.contracts import SettingsChange
from test_windows_manual_adopt import nat, manual_files
from test_windows_native_deployment import native_ctx, standalone, snap

@pytest.mark.parametrize("hz,fps", [(180,171),(144,137),(165,157),(59.94,57)])
def test_vrr_target(hz,fps):
    assert target(hz,True)==fps
    assert target(hz,None)==fps
    assert target(hz,False)==int(hz+.5)

@pytest.mark.parametrize("hz", [0, -1, float("nan"), float("inf"), 1001])
def test_bad_refresh(hz):
    with pytest.raises(ValueError):
        target(hz,True)

def test_config_modes_and_overrides(tmp_path):
    path=tmp_path/"config.toml"
    assert Config.load(path).dmfg_mode=="auto"
    path.write_text("dmfg_target=169")
    cfg=Config.load(path)
    assert cfg.dmfg_mode=="manual" and cfg.dmfg_target==169
    screens=(Display("Primary",180,None,"mapping failed",True),Display("Second",144,False))
    cfg.target_display="Second"
    assert resolve(cfg,screens)[0]==144
    cfg.target_vrr="on"
    assert resolve(cfg,screens)[0]==137
    cfg.target_vrr="auto";cfg.target_display=""
    fps,detail=resolve(cfg,screens)
    assert fps==171 and "Unknown" in detail and "assumption" in detail
    cfg.dmfg_mode="auto";cfg.save(path)
    assert Config.load(path).dmfg_mode=="auto"
    assert production.validate_settings(SettingsChange(dmfg_mode="auto",target_vrr="off"))=={
        "dmfg_mode":"auto","target_vrr":"off"}

def test_auto_resolves_only_new_or_explicit(nat,tmp_path,monkeypatch):
    world,m,fetcher,dep,ev=nat
    g=standalone(tmp_path)
    ctx=native_ctx(world,fetcher,dep,[g])
    monkeypatch.setattr("xemfg.core.display.displays",lambda:(Display("Test",144,True,primary=True),))
    ctx.config.dmfg_mode="auto"
    with dep.activated():
        prep=apply.build(ctx,g,apply.Request())
        assert prep.opts.dmfg_target==137 and prep.opts.dmfg_mode=="auto"
        assert install.install(ctx,g,apply.Request(dmfg_target=169),yes=True).ok
        prep=apply.build(ctx,g,apply.Request(mode="repair"))
        assert prep.opts.dmfg_target==169 and prep.opts.dmfg_mode=="manual"
        prep=apply.build(ctx,g,apply.Request(dmfg_auto=True))
        assert prep.opts.dmfg_target==137 and prep.opts.dmfg_mode=="auto"

@pytest.mark.parametrize("original", ["true","false","auto"])
def test_adopted_spoof_preserved_apply_restore(nat,tmp_path,original):
    world,m,fetcher,dep,ev=nat
    files=manual_files(m)
    files["OptiScaler.ini"]+=f"[Spoofing]\r\nDxgi = {original}\r\nOtherKey = keep\r\n".encode()
    game=standalone(tmp_path,files=files)
    ctx=native_ctx(world,fetcher,dep,[game])
    path=game.exe.parent/"OptiScaler.ini"
    before=path.read_bytes()
    with dep.activated():
        plan=adopt.build_adopt(ctx,game)
        assert install.run_plan(ctx,plan,yes=True)
        assert path.read_bytes()==before
        # No explicit toggle on repair: retain the owner's actual INI spelling/value.
        assert install.install(ctx,game,apply.Request(mode="repair"),yes=True).ok
        assert ini.Ini(ini.read_text(path)).get("Spoofing","Dxgi")==original
        desired=original!="true"
        assert install.install(ctx,game,apply.Request(gpu_spoof=desired),yes=True).ok
        live=ini.Ini(ini.read_text(path))
        assert live.get("Spoofing","Dxgi")==str(desired).lower()
        assert live.get("Spoofing","OtherKey")=="keep"
        assert uninstall.uninstall(ctx,game,yes=True)
        live=ini.Ini(ini.read_text(path))
        assert live.get("Spoofing","Dxgi")==original
        assert live.get("Spoofing","OtherKey")=="keep"

def test_amd_gui_settings_and_custom_target(qtbot,monkeypatch):
    from xemfg.gui.settings_page import SettingsPage
    from xemfg.gui.contracts import SettingsSnapshot, RenderGpu
    from xemfg.gui.fixtures import FixtureBackend
    page=SettingsPage();qtbot.addWidget(page)
    settings=SettingsSnapshot(dmfg_mode="auto",displays=(Display("Test",180,None,primary=True),))
    page.show_settings(settings)
    assert not page.dmfg.isEnabled()
    assert page.target_vrr.itemText(page.target_vrr.findData("auto"))=="Auto"
    assert page.values()["target_vrr"]=="auto"
    assert "171 FPS" in page.target_info.text() and "Unknown" in page.target_info.text()
    page.target_vrr.setCurrentIndex(page.target_vrr.findData("off"))
    assert "180 FPS" in page.target_info.text()
    assert page.values()["target_vrr"]=="off"
    page.dmfg_mode.setCurrentIndex(page.dmfg_mode.findData("manual"))
    page.dmfg.setValue(159)
    assert page.values()["dmfg_target"]==159

def test_spoof_is_amd_only(nat,tmp_path,monkeypatch):
    from xemfg.core.ops.common import OpError
    world,m,fetcher,dep,ev=nat
    game=standalone(tmp_path)
    ctx=native_ctx(world,fetcher,dep,[game])
    monkeypatch.setattr(ctx,"gpu_selection",lambda *args:SimpleNamespace(gpu=SimpleNamespace(amd=False)))
    with pytest.raises(OpError,match="only"):
        apply.resolve_options(ctx,game,apply.Request(fsr4="nightly",gpu_spoof=True),None)

def test_fresh_amd_defaults_off(nat,tmp_path):
    world,m,fetcher,dep,ev=nat
    game=standalone(tmp_path)
    ctx=native_ctx(world,fetcher,dep,[game])
    with dep.activated():
        assert install.install(ctx,game,apply.Request(),yes=True).ok
    live=ini.Ini(ini.read_text(game.exe.parent/"OptiScaler.ini"))
    assert live.get("Spoofing","Dxgi")=="false"

def test_fresh_auto_preserves_live_manual_target(nat,tmp_path):
    world,m,fetcher,dep,ev=nat
    files=manual_files(m)
    game=standalone(tmp_path,files=files)
    ctx=native_ctx(world,fetcher,dep,[game])
    ctx.config.dmfg_mode="auto"
    with dep.activated():
        opts=apply.resolve_options(ctx,game,apply.Request(),None)
        assert opts.dmfg_target==169 and opts.dmfg_mode=="manual"

def test_fresh_install_defaults_to_3x_and_rounds_at_most(nat,tmp_path):
    world,m,fetcher,dep,ev=nat
    game=standalone(tmp_path)
    ctx=native_ctx(world,fetcher,dep,[game])
    with dep.activated():
        assert install.install(ctx,game,apply.Request(),yes=True).ok
    live=ini.Ini(ini.read_text(game.exe.parent/"OptiScaler.ini"))
    assert live.get("XeFG","InterpolationCount")=="2"   # 2 = 3X
    assert live.get("XeFG","RoundingDMFG")=="0"         # 0 = at most the target

def test_fresh_install_preserves_explicit_mfg_values(nat,tmp_path,monkeypatch):
    import fakeset
    from test_windows_native_deployment import native_sets
    world,m,fetcher,dep,ev=nat
    template=fakeset.STOCK_INI.replace(
        "DynamicMFG=auto\r\nFramerateTargetDMFG=auto\r\n",
        "InterpolationCount=1\r\nRoundingDMFG=2\r\nDynamicMFG=auto\r\nFramerateTargetDMFG=auto\r\n")
    monkeypatch.setattr(fakeset,"STOCK_INI",template)
    _,fetcher=native_sets(world)
    game=standalone(tmp_path)
    ctx=native_ctx(world,fetcher,dep,[game])
    with dep.activated():
        assert install.install(ctx,game,apply.Request(),yes=True).ok
    live=ini.Ini(ini.read_text(game.exe.parent/"OptiScaler.ini"))
    assert live.get("XeFG","InterpolationCount")=="1"
    assert live.get("XeFG","RoundingDMFG")=="2"

def test_nvidia_spoof_label_and_amd_only_visibility(qtbot):
    from xemfg.gui import lifecycle
    from xemfg.gui.contracts import (Compatibility, ConfigSelection, GameEntry, OptiScalerStatus, Readiness, RenderGpu)
    from xemfg.gui.games_page import GamesModel, GamesPage
    page=GamesPage();qtbot.addWidget(page);page.resize(1280,800);page.show()
    game=GameEntry("k","T",("DirectX 12",),"T.exe","C:/g",Compatibility("native-fg","s"),OptiScalerStatus(True,"Managed"),
                   current=ConfigSelection("dmfg:171","FSRFG",None,"false"),readiness=Readiness("review","ok"))
    def render(gpu):
        view=lifecycle.view_of(game,gpu,lifecycle.Ctx())
        page.render(GamesModel(games=[game],views={"k":view},counts={},selected=game,view=view,
                               draft=game.current,gpu=gpu,total=1,phase="ready"))
    render(RenderGpu("RX 7600","AMD",True))
    page.adv_toggle.setChecked(True)
    assert page.chk_spoof.text().startswith("Report a different GPU")
    assert not page.chk_spoof.isHidden()
    render(RenderGpu("RTX 4090","NVIDIA",False))
    assert page.chk_spoof.isHidden()

def test_auto_target_writes_only_xefg_target(nat,tmp_path,monkeypatch):
    world,m,fetcher,dep,ev=nat
    game=standalone(tmp_path)
    ctx=native_ctx(world,fetcher,dep,[game])
    monkeypatch.setattr("xemfg.core.display.displays",lambda:(Display("Test",144,True,primary=True),))
    path=game.exe.parent/"OptiScaler.ini"
    with dep.activated():
        assert install.install(ctx,game,apply.Request(dmfg_target=120),yes=True).ok
        text=ini.read_text(path).replace(
            "DynamicMFG=true\r\n","DynamicMFG=true\r\nTargetAsCapDMFG=true\r\n")
        ini.write_text(path,text+"\r\n[Framerate]\r\nFramerateLimit=120\r\n")
        prep=apply.build(ctx,game,apply.Request(dmfg_auto=True))
        diff="\n".join(t.diff for t in prep.plan.texts)
        changed=[line.strip() for line in diff.splitlines()
                 if line[:1] in "+-" and not line.startswith(("+++","---"))]
        assert changed==["-FramerateTargetDMFG=120","+FramerateTargetDMFG=137"]
        assert install.run_plan(ctx,prep.plan,yes=True)
    live=ini.Ini(ini.read_text(path))
    assert live.get("XeFG","FramerateTargetDMFG")=="137"
    assert live.get("XeFG","TargetAsCapDMFG")=="true"
    assert live.get("Framerate","FramerateLimit")=="120"
    assert live.get("DLSSG","FramerateTargetDMFG")=="auto"
