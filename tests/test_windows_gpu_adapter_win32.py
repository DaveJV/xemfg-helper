"""Focused tests for ``xemfg.core.windows.gpu_win``.

The tests run on Linux and Windows. The native SetupAPI DLL is replaced by a
small fake that implements only the read-only calls the adapter makes; one
opt-in smoke test reads real hardware without changing anything.
"""
from __future__ import annotations

import ctypes
import os
import sys

import pytest

from xemfg.core.gpu import CHIPS, PROFILES
from xemfg.core.windows import gpu_win as win


def record(instance_id: str, hardware_id: str, *, compatible: tuple[str, ...] = (),
           description: str = "", service: str | None = None,
           driver_key: str | None = None, location: str = "") -> win.AdapterRecord:
    return win.AdapterRecord(instance_id, (hardware_id,), compatible, description,
                             service, driver_key, location)


def device(instance: str, hardware: str, *, compatible: tuple[str, ...] = (),
           description: str = "", service: str | None = None,
           driver_key: str | None = None, location: str = "") -> dict:
    props: dict[int, tuple[int, str | list[str]]] = {
        win.SPDRP_HARDWAREID: (win.REG_MULTI_SZ, [hardware]),
    }
    if compatible:
        props[win.SPDRP_COMPATIBLEIDS] = (win.REG_MULTI_SZ, list(compatible))
    if description:
        props[win.SPDRP_DEVICEDESC] = (win.REG_SZ, description)
    if service:
        props[win.SPDRP_SERVICE] = (win.REG_SZ, service)
    if driver_key:
        props[win.SPDRP_DRIVER] = (win.REG_SZ, driver_key)
    if location:
        props[win.SPDRP_LOCATION_INFORMATION] = (win.REG_SZ, location)
    return {"instance": instance, "props": props}


class FakeSetupApi:
    """Minimal read-only setupapi.dll double; every called function is recorded."""

    def __init__(self, devices: list[dict]):
        self.devices = list(devices)
        self.calls: list[str] = []
        self.last_error = 0
        self.handle = 0x1234
        self.SetupDiGetClassDevsW = self._get_class_devs
        self.SetupDiEnumDeviceInfo = self._enum_device_info
        self.SetupDiGetDeviceRegistryPropertyW = self._get_property
        self.SetupDiGetDeviceInstanceIdW = self._get_instance_id
        self.SetupDiDestroyDeviceInfoList = self._destroy

    def get_last_error(self) -> int:
        return self.last_error

    def _get_class_devs(self, *_args) -> int:
        self.calls.append("SetupDiGetClassDevsW")
        return self.handle

    def _enum_device_info(self, _handle, index, info_ptr) -> int:
        self.calls.append("SetupDiEnumDeviceInfo")
        if int(index) >= len(self.devices):
            self.last_error = win.ERROR_NO_MORE_ITEMS
            return 0
        info = ctypes.cast(info_ptr, ctypes.POINTER(win.SP_DEVINFO_DATA)).contents
        info.DevInst = int(index)
        return 1

    def _device(self, info_ptr) -> dict:
        info = ctypes.cast(info_ptr, ctypes.POINTER(win.SP_DEVINFO_DATA)).contents
        return self.devices[int(info.DevInst)]

    @staticmethod
    def _set_dword(ptr, value: int) -> None:
        if ptr:
            ctypes.cast(ptr, ctypes.POINTER(ctypes.c_uint32)).contents.value = value

    def _get_property(self, _handle, info_ptr, prop, kind_ptr, buf, size, required_ptr) -> int:
        self.calls.append("SetupDiGetDeviceRegistryPropertyW")
        entry = self._device(info_ptr)["props"].get(int(prop))
        if entry is None:
            self.last_error = win.ERROR_INVALID_DATA
            return 0
        kind, value = entry
        text = ("\x00".join(value) + "\x00\x00") if kind == win.REG_MULTI_SZ else (value + "\x00")
        data = text.encode("utf-16-le")
        self._set_dword(required_ptr, len(data))
        if not buf or int(size) == 0 or len(data) > int(size):
            self.last_error = win.ERROR_INSUFFICIENT_BUFFER
            return 0
        ctypes.memmove(buf, data, len(data))
        self._set_dword(kind_ptr, kind)
        self.last_error = 0
        return 1

    def _get_instance_id(self, _handle, info_ptr, buf, size, required_ptr) -> int:
        self.calls.append("SetupDiGetDeviceInstanceIdW")
        text = self._device(info_ptr)["instance"] + "\x00"
        self._set_dword(required_ptr, len(text))
        if len(text) > int(size):
            self.last_error = win.ERROR_INSUFFICIENT_BUFFER
            return 0
        buf.value = text[:-1]
        self.last_error = 0
        return 1

    def _destroy(self, _handle) -> int:
        self.calls.append("SetupDiDestroyDeviceInfoList")
        return 1


@pytest.fixture
def setupapi_factory():
    """Build a fake SetupAPI and the native source that reads it."""

    def build(*devices: dict):
        api = FakeSetupApi(list(devices))
        source = win.Win32GpuSource(win.SetupApi(dll=api, last_error=api.get_last_error))
        return source, api

    return build


@pytest.fixture
def amd_records():
    return [
        record(r"PCI\VEN_1002&DEV_7550&SUBSYS_00000000&REV_C0\4&1",
               r"PCI\VEN_1002&DEV_7550&SUBSYS_00000000&REV_C0", location="PCI bus 3, device 0, function 0"),
        record(r"PCI\VEN_10DE&DEV_2684&SUBSYS_00000000&REV_A1\4&2",
               r"PCI\VEN_10DE&DEV_2684&SUBSYS_00000000&REV_A1", location="PCI bus 1, device 0, function 0"),
    ]


# ------------------------------------------------------------------ native path


def test_native_enumerator_reads_only_the_allowed_setupapi_calls(setupapi_factory):
    source, api = setupapi_factory(
        device(r"PCI\VEN_1002&DEV_7550&SUBSYS_00000000&REV_C0\4&1",
               r"PCI\VEN_1002&DEV_7550&SUBSYS_00000000&REV_C0",
               description="AMD Radeon RX 9070 XT", service="amdkmdag",
               driver_key=r"{4d36e968-e325-11ce-bfc1-08002be10318}\0000",
               location="PCI bus 3, device 0, function 0"),
        device(r"PCI\VEN_10DE&DEV_2684&SUBSYS_00000000&REV_A1\4&2",
               r"PCI\VEN_10DE&DEV_2684&SUBSYS_00000000&REV_A1",
               description="NVIDIA GeForce RTX 2080", service="nvlddmkm",
               location="PCI bus 1, device 0, function 0"),
        device(r"PCI\VEN_8086&DEV_56A0&SUBSYS_00000000&REV_08\4&3",
               r"PCI\VEN_8086&DEV_56A0&SUBSYS_00000000&REV_08",
               description="Intel Arc A770", service="igfx",
               location="PCI bus 2, device 0, function 0"),
        device(r"ROOT\BasicDisplay\0000", r"ROOT\BasicDisplay"),
    )
    snap = source.snapshot()
    assert snap.complete and snap.error == ""
    assert len(snap.adapters) == 4
    assert [g.pci_id for g in win.gpus_from_records(snap.adapters)] == ["10de:2684", "8086:56a0", "1002:7550"]

    allowed = {"SetupDiGetClassDevsW", "SetupDiEnumDeviceInfo", "SetupDiGetDeviceRegistryPropertyW",
               "SetupDiGetDeviceInstanceIdW", "SetupDiDestroyDeviceInfoList"}
    assert set(api.calls) <= allowed
    assert api.calls[-1] == "SetupDiDestroyDeviceInfoList"
    assert "SetupDiGetDeviceRegistryPropertyW" in api.calls


def test_native_enumerator_preserves_description_service_driver_and_location(setupapi_factory):
    source, _api = setupapi_factory(
        device(r"PCI\VEN_1002&DEV_73BF&SUBSYS_00000000&REV_C1\4&1",
               r"PCI\VEN_1002&DEV_73BF&SUBSYS_00000000&REV_C1",
               description="AMD Radeon RX 6800 XT", service="amdkmdag",
               driver_key=r"{4d36e968-e325-11ce-bfc1-08002be10318}\0000",
               location="PCI bus 3, device 0, function 0"),
    )
    snap = source.snapshot()
    [adapter] = snap.adapters
    assert (adapter.description, adapter.service, adapter.driver_key, adapter.location_info) == (
        "AMD Radeon RX 6800 XT", "amdkmdag", r"{4d36e968-e325-11ce-bfc1-08002be10318}\0000",
        "PCI bus 3, device 0, function 0")
    [gpu] = win.gpus_from_records(snap.adapters)
    assert gpu.driver == "amdkmdag" and gpu.slot == "0000:03:00.0" and not gpu.boot_vga


def test_native_multi_sz_keeps_every_hardware_id(setupapi_factory):
    wanted = r"PCI\VEN_1002&DEV_73BF&SUBSYS_00000000&REV_C1"
    dev = device(r"PCI\VEN_1002&DEV_73BF&SUBSYS_00000000&REV_C1\4&1", r"ROOT\First")
    dev["props"][win.SPDRP_HARDWAREID] = (win.REG_MULTI_SZ, [r"ROOT\First", wanted])
    source, _api = setupapi_factory(dev)
    [adapter] = source.snapshot().adapters
    assert adapter.hardware_ids == (r"ROOT\First", wanted)
    [gpu] = win.gpus_from_records([adapter])
    assert gpu.device_id == 0x73BF


def test_enumeration_failure_is_incomplete_and_never_fabricates_gpus():
    class FailingApi:
        def display_adapters(self):
            raise OSError("setupapi unavailable")

    snap = win.Win32GpuSource(FailingApi()).snapshot()
    assert not snap.complete and snap.adapters == () and "setupapi unavailable" in snap.error
    adapted = win.snapshot(win.Win32GpuSource(FailingApi()))
    assert adapted.gpus == [] and not adapted.complete


def test_missing_native_api_is_an_incomplete_empty_snapshot(monkeypatch):
    monkeypatch.delattr(ctypes, "WinDLL", raising=False)
    snap = win.SetupApi().display_adapters()
    assert not snap.complete and snap.adapters == ()
    assert "Windows" in snap.error
    assert win.detect() == []


def test_incomplete_static_source_stays_empty_and_incomplete():
    src = win.StaticGpuSource([], complete=False, error="enumeration cut short")
    snap = win.snapshot(src)
    assert snap.gpus == [] and not snap.complete and snap.error == "enumeration cut short"


# ------------------------------------------------------------------ AMD mapping


@pytest.mark.parametrize("device_id,gc,chip,profile", [
    (0x7550, (12, 0, 1), "Navi 48", "rdna4"),
    (0x744C, (11, 0, 0), "Navi 31", "rdna3"),
    (0x747E, (11, 0, 3), "Navi 32", "rdna3"),
    (0x7480, (11, 0, 2), "Navi 33", "rdna3"),
    (0x73BF, (10, 3, 0), "Navi 21", "rdna2"),
    (0x73DF, (10, 3, 2), "Navi 22", "rdna2"),
    (0x73EF, (10, 3, 4), "Navi 23", "rdna2"),
    (0x743F, (10, 3, 5), "Navi 24", "rdna2"),
    (0x731F, (10, 1, 10), "Navi 10", "rdna1"),
    (0x7340, (10, 1, 1), "Navi 14", "rdna1-lite"),
    (0x7360, (10, 1, 2), "Navi 12", "rdna1-lite"),
    (0x15BF, (11, 0, 1), "Phoenix / Hawk Point", "rdna3-igpu"),
    (0x15C8, (11, 0, 4), "Phoenix 2 / Hawk Point 2", "rdna3-igpu"),
    (0x150E, (11, 5, 0), "Strix Point", "strix-point"),
    (0x1586, (11, 5, 1), "Strix Halo", "strix-halo"),
    (0x1114, (11, 5, 2), "Krackan Point", "rdna3-igpu"),
    (0x163F, (10, 3, 1), "Van Gogh", "van-gogh"),
    (0x1681, (10, 3, 3), "Rembrandt", "rdna2-igpu"),
    (0x13C0, (10, 3, 6), "Raphael / Granite Ridge", "rdna2-igpu"),
    (0x1506, (10, 3, 7), "Mendocino", "rdna2-igpu"),
])
def test_verified_amd_ids_use_the_existing_chips_row(device_id, gc, chip, profile):
    hid = f"PCI\\VEN_1002&DEV_{device_id:04X}&SUBSYS_00000000&REV_C0"
    [gpu] = win.detect([record(f"{hid}\\4&1", hid, location="PCI bus 3, device 0, function 0")])
    assert gpu.vendor_id == 0x1002 and gpu.device_id == device_id
    assert gpu.gc == gc and gpu.chip == chip and gpu.detected == profile
    assert gpu.known and gpu.profile.key == profile
    assert (gpu.chip, gpu.examples, gpu.detected) == CHIPS[gc]


def test_every_amd_mapping_references_an_existing_chips_row():
    assert win.AMD_PCI_GC
    for device_id, gc in win.AMD_PCI_GC.items():
        assert 0 <= device_id <= 0xFFFF
        assert gc in CHIPS, f"0x{device_id:04X} points at a missing CHIPS row {gc}"
        assert CHIPS[gc][2] in PROFILES


def test_older_vega_and_polaris_ids_are_not_mapped_to_rdna_profiles():
    # These are real AMD display ids, but no existing CHIPS row describes them.
    for device_id in (0x1638, 0x15DD, 0x687F, 0x67DF):
        assert device_id not in win.AMD_PCI_GC
        assert win.amd_gc(0x1002, device_id) is None


def test_known_amd_but_unmapped_family_stays_unknown():
    # Sephiroth (Steam Deck OLED) and Krackan2 are real pci.ids names without an exact
    # row in the existing CHIPS table. Identification must not become a profile guess.
    for device_id in (0x1435, 0x1902, 0x164C, 0x164D):
        hid = f"PCI\\VEN_1002&DEV_{device_id:04X}&SUBSYS_00000000&REV_C0"
        [gpu] = win.detect([record(f"{hid}\\4&1", hid)])
        assert gpu.gc is None and gpu.chip is None and gpu.detected == "other"
        assert not gpu.known and gpu.profile.model is None and gpu.profile.cyboman is None
        assert win.amd_gc(0x1002, device_id) is None


# ------------------------------------------------------------------ vendors and unknown data


def test_nvidia_and_intel_are_identified_but_get_no_amd_profile():
    nv = r"PCI\VEN_10DE&DEV_2684&SUBSYS_00000000&REV_A1"
    intel = r"PCI\VEN_8086&DEV_56A0&SUBSYS_00000000&REV_08"
    gpus = win.detect([
        record(nv + r"\4&1", nv, location="PCI bus 1, device 0, function 0"),
        record(intel + r"\4&2", intel, location="PCI bus 2, device 0, function 0"),
    ])
    assert [g.vendor for g in gpus] == ["NVIDIA", "Intel"]
    assert [g.pci_id for g in gpus] == ["10de:2684", "8086:56a0"]
    assert all(not g.amd and not g.known and g.gc is None for g in gpus)
    assert all(g.detected == "other" and g.profile.model is None and g.profile.cyboman is None for g in gpus)


def test_unknown_amd_device_is_other_and_never_guesses_a_profile():
    hid = r"PCI\VEN_1002&DEV_1234&SUBSYS_00000000&REV_00"
    [gpu] = win.detect([record(hid + r"\4&1", hid, location="PCI bus 6, device 0, function 0")])
    assert gpu.vendor == "AMD" and gpu.amd and gpu.pci_id == "1002:1234"
    assert gpu.gc is None and gpu.chip is None and gpu.detected == "other"
    assert not gpu.known and gpu.profile.key == "other"
    assert gpu.profile.model is None and gpu.profile.cyboman is None


def test_non_pci_display_adapters_are_skipped_conservatively():
    snap = win.snapshot([record(r"ROOT\BasicDisplay\0000", r"ROOT\BasicDisplay")])
    assert len(snap.adapters) == 1 and snap.gpus == []
    assert win.record_pci_id(snap.adapters[0]) is None


# ------------------------------------------------------------------ ids and slots


@pytest.mark.parametrize("value,want", [
    (r"PCI\VEN_10DE&DEV_2684&SUBSYS_1462&REV_A1", (0x10DE, 0x2684)),
    (r"pci\ven_1002&dev_73bf&subsys_0b0c1002&rev_c1", (0x1002, 0x73BF)),
    (r"PCI\VEN_8086&DEV_56A0", (0x8086, 0x56A0)),
    (r"ROOT\BasicDisplay", None),
    (r"PCI\SUBSYS_00001002&REV_C0", None),
    ("", None),
])
def test_pci_id_parsing(value, want):
    assert win.parse_pci_id(value) == want
    assert win.parse_hardware_id(value) == want


def test_pci_id_uses_hardware_ids_before_compatible_ids():
    rec = win.AdapterRecord("x", (), (r"PCI\VEN_8086&DEV_56A0",), "", None, None, "")
    assert win.record_pci_id(rec) == (0x8086, 0x56A0)
    rec = win.AdapterRecord("x", (r"PCI\VEN_1002&DEV_73BF",), (r"PCI\VEN_8086&DEV_56A0",), "", None, None, "")
    assert win.record_pci_id(rec) == (0x1002, 0x73BF)


@pytest.mark.parametrize("location,want", [
    ("PCI bus 3, device 0, function 0", "0000:03:00.0"),
    ("PCI bus 0,device 2,function 0", "0000:00:02.0"),
    ("pci BUS 255, DEVICE 31, FUNCTION 7", "0000:ff:1f.7"),
    ("PCI bus 3, device 0", None),
    ("PCI bus 256, device 0, function 0", None),
    ("PCI bus 0, device 32, function 0", None),
    ("PCI bus 0, device 0, function 8", None),
    ("", None),
])
def test_slot_from_location(location, want):
    assert win.slot_from_location(location) == want


def test_slot_falls_back_to_the_stable_instance_id():
    hid = r"PCI\VEN_1002&DEV_73BF&SUBSYS_00000000&REV_C1"
    instance = hid + r"\4&2e9a1b3c&0&0008"
    [gpu] = win.detect([record(instance, hid)])
    assert gpu.slot == instance and gpu.card == "card0"


# ------------------------------------------------------------------ multi-GPU and duplicates


def test_multi_gpu_keeps_every_adapter_and_uses_stable_pci_slots(amd_records):
    intel = record(r"PCI\VEN_8086&DEV_56A0&SUBSYS_00000000&REV_08\4&3",
                   r"PCI\VEN_8086&DEV_56A0&SUBSYS_00000000&REV_08",
                   location="PCI bus 0, device 2, function 0")
    gpus = win.detect([*amd_records, intel])
    assert len(gpus) == 3
    assert [g.slot for g in gpus] == ["0000:00:02.0", "0000:01:00.0", "0000:03:00.0"]
    assert [g.card for g in gpus] == ["card0", "card1", "card2"]
    assert len({g.slot.casefold() for g in gpus}) == 3


def test_duplicate_display_nodes_are_collapsed():
    hid = r"PCI\VEN_1002&DEV_73BF&SUBSYS_00000000&REV_C1"
    instance = hid + r"\4&1"
    gpus = win.detect([record(instance, hid, location="PCI bus 3, device 0, function 0")] * 2)
    assert len(gpus) == 1 and gpus[0].slot == "0000:03:00.0"


# ------------------------------------------------------------------ public shapes


def test_detect_accepts_records_a_static_source_and_a_native_source(setupapi_factory):
    rec = record(r"PCI\VEN_1002&DEV_73BF&SUBSYS_00000000&REV_C1\4&1",
                 r"PCI\VEN_1002&DEV_73BF&SUBSYS_00000000&REV_C1",
                 location="PCI bus 3, device 0, function 0")
    assert [g.device_id for g in win.detect([rec])] == [0x73BF]
    assert [g.device_id for g in win.detect(win.StaticGpuSource([rec]))] == [0x73BF]
    assert [g.device_id for g in win.enumerate_gpus([rec])] == [0x73BF]
    snap = win.snapshot([rec])
    assert snap.adapters == (rec,) and snap.complete
    source, _api = setupapi_factory(device(rec.instance_id, rec.hardware_ids[0],
                                           location=rec.location_info))
    assert [g.device_id for g in win.detect(source)] == [0x73BF]


# ------------------------------------------------------------------ optional real hardware


@pytest.mark.skipif(sys.platform != "win32", reason="real SetupAPI enumeration is Windows-only")
@pytest.mark.skipif(os.environ.get("XEMFG_REAL_GPU_SMOKE") != "1",
                    reason="set XEMFG_REAL_GPU_SMOKE=1 to read real display adapters")
def test_real_windows_gpu_enumeration_smoke_is_read_only():
    snap = win.snapshot()
    assert snap.complete, snap.error
    assert snap.adapters
    for gpu in snap.gpus:
        assert 0 <= gpu.vendor_id <= 0xFFFF and 0 <= gpu.device_id <= 0xFFFF
        assert gpu.detected in PROFILES
        assert gpu.slot
    assert len({gpu.slot.casefold() for gpu in snap.gpus}) == len(snap.gpus)
