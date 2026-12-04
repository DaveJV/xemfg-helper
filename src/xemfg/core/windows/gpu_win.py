"""Read-only native Windows GPU enumeration for the existing ``core.gpu`` model.

Linux detection lives in :mod:`xemfg.core.gpu` and reads sysfs. Windows has no
sysfs (and no ``amdgpu`` ``ip_discovery``), so this module enumerates present
display adapters through SetupAPI (``setupapi.dll``) and builds the same
``Gpu`` records the rest of xemfg already understands.

What is read
------------
Only these read-only SetupAPI calls are made:

* ``SetupDiGetClassDevsW`` with the display class GUID and ``DIGCF_PRESENT``
* ``SetupDiEnumDeviceInfo``
* ``SetupDiGetDeviceRegistryPropertyW`` for ``SPDRP_HARDWAREID``,
  ``SPDRP_COMPATIBLEIDS``, ``SPDRP_DEVICEDESC``, ``SPDRP_SERVICE``,
  ``SPDRP_DRIVER`` and ``SPDRP_LOCATION_INFORMATION``
* ``SetupDiGetDeviceInstanceIdW``
* ``SetupDiDestroyDeviceInfoList``

No ``SetupDiSet*``, registry write, driver/service control, WMI, subprocess or
file write is used. The module imports on Linux; the Win32 DLL is bound lazily
and can be injected for tests.

Identification versus compatibility
-----------------------------------
A PCI vendor/device id identifies hardware. For a small, verified set of AMD
device ids this adapter copies the matching row from the existing
:data:`xemfg.core.gpu.CHIPS` table, so the rest of xemfg can classify the chip
family exactly as it does on Linux. That classification is *identification*:
it does not prove that a Windows driver, a Windows build, or a particular FSR4
DLL will work at runtime. Unknown AMD ids stay ``other``; no profile is guessed
from a marketing name, a driver name or a vendor id alone.

Where the AMD ids come from
---------------------------
Device ids and chip/family names are factual data from the PCI ID Repository,
vendor 1002 (https://pci-ids.ucw.cz/read/PC/1002, retrieved 2026-12-01). That
database is distributed under GPL-2.0-or-later or BSD-3-Clause and is a
compilation of factual data; only ids and family names are used here, and no
code or database text is copied. The graphics-core (GC) tuple and profile are
not inferred from ``pci.ids``: they are assigned only when the reported chip
or family name matches an existing row in ``core.gpu.CHIPS``. A device whose
family has no existing row remains unknown.
"""
from __future__ import annotations

import ctypes
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Protocol

from ..gpu import CHIPS, Gpu

# Fixed-width stand-ins for ctypes.wintypes (which is not reliably importable off Windows).
DWORD = ctypes.c_uint32
BOOL = ctypes.c_int32
HANDLE = ctypes.c_void_p
ULONG_PTR = ctypes.c_size_t

INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
ERROR_INSUFFICIENT_BUFFER = 122
ERROR_NO_MORE_ITEMS = 259
ERROR_INVALID_DATA = 13

# SetupAPI flags and property ids.
DIGCF_PRESENT = 0x00000002

SPDRP_DEVICEDESC = 0x00000000
SPDRP_HARDWAREID = 0x00000001
SPDRP_COMPATIBLEIDS = 0x00000002
SPDRP_SERVICE = 0x00000004
SPDRP_DRIVER = 0x00000009
SPDRP_LOCATION_INFORMATION = 0x0000000D

# Registry value types that carry strings.
REG_SZ = 1
REG_EXPAND_SZ = 2
REG_MULTI_SZ = 7

# {4D36E968-E325-11CE-BFC1-08002BE10318}, GUID_DEVCLASS_DISPLAY.
GUID_DEVCLASS_DISPLAY = (0x4D36E968, 0xE325, 0x11CE,
                         (0xBF, 0xC1, 0x08, 0x00, 0x2B, 0xE1, 0x03, 0x18))

# A PCI hardware id is "PCI\VEN_1002&DEV_73BF&SUBSYS_...&REV_...".
_PCI_ID = re.compile(r"(?:^|\\)VEN_([0-9A-Fa-f]{4})&DEV_([0-9A-Fa-f]{4})(?:&|$)", re.IGNORECASE)
# SetupAPI location text, e.g. "PCI bus 3, device 0, function 0".
_LOCATION = re.compile(r"PCI\s+bus\s+(\d+)\s*,?\s*device\s+(\d+)\s*,?\s*function\s+(\d+)",
                       re.IGNORECASE)


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class SP_DEVINFO_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", DWORD),
        ("ClassGuid", GUID),
        ("DevInst", DWORD),
        ("Reserved", ULONG_PTR),
    ]


@dataclass(frozen=True)
class AdapterRecord:
    """One display-class device, as returned by the native enumerator."""

    instance_id: str = ""
    hardware_ids: tuple[str, ...] = ()
    compatible_ids: tuple[str, ...] = ()
    description: str = ""
    service: str | None = None
    driver_key: str | None = None
    location_info: str = ""


@dataclass(frozen=True)
class AdapterSnapshot:
    """Raw adapters plus whether enumeration itself was complete."""

    adapters: tuple[AdapterRecord, ...] = ()
    complete: bool = True
    error: str = ""


@dataclass
class GpuSnapshot:
    """Adapted ``Gpu`` records plus the evidence the adapter used."""

    gpus: list[Gpu] = field(default_factory=list)
    complete: bool = True
    error: str = ""
    adapters: tuple[AdapterRecord, ...] = ()


class GpuSource(Protocol):
    """Anything that can return raw display-adapter records."""

    def snapshot(self) -> AdapterSnapshot: ...


class StaticGpuSource:
    """Fixed records for tests and hosts without native enumeration."""

    def __init__(self, adapters: Iterable[AdapterRecord] = (), *, complete: bool = True, error: str = ""):
        self._snapshot = AdapterSnapshot(tuple(adapters), complete, error)

    def snapshot(self) -> AdapterSnapshot:
        return self._snapshot


def bind_setupapi(api: Any) -> Any:
    """Set argtypes/restype on the setupapi functions used here."""
    p_info = ctypes.POINTER(SP_DEVINFO_DATA)
    p_dword = ctypes.POINTER(DWORD)
    p_byte = ctypes.POINTER(ctypes.c_ubyte)
    sigs = {
        "SetupDiGetClassDevsW": ([ctypes.POINTER(GUID), ctypes.c_wchar_p, ctypes.c_void_p, DWORD], HANDLE),
        "SetupDiEnumDeviceInfo": ([HANDLE, DWORD, p_info], BOOL),
        "SetupDiGetDeviceRegistryPropertyW": ([HANDLE, p_info, DWORD, p_dword, p_byte, DWORD, p_dword],
                                              BOOL),
        "SetupDiGetDeviceInstanceIdW": ([HANDLE, p_info, ctypes.c_wchar_p, DWORD, p_dword], BOOL),
        "SetupDiDestroyDeviceInfoList": ([HANDLE], BOOL),
    }
    for name, (args, result) in sigs.items():
        fn = getattr(api, name)
        try:
            fn.argtypes = args
            fn.restype = result
        except (AttributeError, TypeError):
            # Python callables used as fakes (bound methods) do not accept ctypes metadata.
            pass
    return api


class SetupApi:
    """Read-only SetupAPI display enumeration. Binds lazily on Windows."""

    def __init__(self, dll: Any = None, last_error: Callable[[], int] | None = None):
        self._dll = dll
        self._bound = False
        self._last_error = last_error or getattr(ctypes, "get_last_error", lambda: 0)

    def _module(self) -> Any:
        if self._dll is None:
            windll = getattr(ctypes, "WinDLL", None)
            if windll is None:
                return None
            self._dll = windll("setupapi", use_last_error=True)
        if not self._bound:
            bind_setupapi(self._dll)
            self._bound = True
        return self._dll

    def display_adapters(self) -> AdapterSnapshot:
        """Every present display-class device. A failed enumeration is incomplete, not empty success."""
        api = self._module()
        if api is None:
            return AdapterSnapshot(complete=False, error="SetupAPI enumeration is only available on Windows")
        guid = GUID(*GUID_DEVCLASS_DISPLAY[:3], (ctypes.c_ubyte * 8)(*GUID_DEVCLASS_DISPLAY[3]))
        handle = api.SetupDiGetClassDevsW(ctypes.byref(guid), None, None, DIGCF_PRESENT)
        if not handle or handle == INVALID_HANDLE_VALUE:
            return AdapterSnapshot(complete=False,
                                   error=f"SetupDiGetClassDevsW failed ({self._last_error()})")
        records: list[AdapterRecord] = []
        complete, error = True, ""
        try:
            index = 0
            while True:
                info = SP_DEVINFO_DATA()
                info.cbSize = ctypes.sizeof(SP_DEVINFO_DATA)
                if not api.SetupDiEnumDeviceInfo(handle, index, ctypes.byref(info)):
                    code = self._last_error()
                    if code != ERROR_NO_MORE_ITEMS:
                        complete, error = False, f"SetupDiEnumDeviceInfo failed ({code})"
                    break
                records.append(self._record(api, handle, info))
                index += 1
        finally:
            api.SetupDiDestroyDeviceInfoList(handle)
        return AdapterSnapshot(tuple(records), complete, error)

    def _record(self, api: Any, handle: Any, info: SP_DEVINFO_DATA) -> AdapterRecord:
        return AdapterRecord(
            instance_id=self._instance_id(api, handle, info),
            hardware_ids=tuple(self._strings(api, handle, info, SPDRP_HARDWAREID)),
            compatible_ids=tuple(self._strings(api, handle, info, SPDRP_COMPATIBLEIDS)),
            description=self._string(api, handle, info, SPDRP_DEVICEDESC) or "",
            service=self._string(api, handle, info, SPDRP_SERVICE) or None,
            driver_key=self._string(api, handle, info, SPDRP_DRIVER) or None,
            location_info=self._string(api, handle, info, SPDRP_LOCATION_INFORMATION) or "",
        )

    def _property(self, api: Any, handle: Any, info: SP_DEVINFO_DATA,
                  prop: int) -> tuple[int, bytes] | None:
        required = DWORD(0)
        # Size query: SetupAPI returns FALSE with ERROR_INSUFFICIENT_BUFFER and fills RequiredSize.
        api.SetupDiGetDeviceRegistryPropertyW(handle, ctypes.byref(info), prop, None, None, 0,
                                              ctypes.byref(required))
        if required.value == 0:
            return None
        buf = (ctypes.c_ubyte * required.value)()
        kind = DWORD(0)
        if not api.SetupDiGetDeviceRegistryPropertyW(handle, ctypes.byref(info), prop,
                                                     ctypes.byref(kind), buf, required.value,
                                                     ctypes.byref(required)):
            return None
        return kind.value, bytes(buf[:required.value])

    def _string(self, api: Any, handle: Any, info: SP_DEVINFO_DATA, prop: int) -> str | None:
        raw = self._property(api, handle, info, prop)
        if raw is None:
            return None
        kind, data = raw
        if kind not in (REG_SZ, REG_EXPAND_SZ, REG_MULTI_SZ):
            return None
        return _decode_string(data)

    def _strings(self, api: Any, handle: Any, info: SP_DEVINFO_DATA, prop: int) -> list[str]:
        raw = self._property(api, handle, info, prop)
        if raw is None:
            return []
        kind, data = raw
        if kind not in (REG_SZ, REG_EXPAND_SZ, REG_MULTI_SZ):
            return []
        if kind == REG_MULTI_SZ:
            return [part for part in data.decode("utf-16-le", errors="replace").split("\x00") if part]
        text = _decode_string(data)
        return [text] if text else []

    def _instance_id(self, api: Any, handle: Any, info: SP_DEVINFO_DATA) -> str:
        size = 512
        while size <= 32768:
            buf = ctypes.create_unicode_buffer(size)
            required = DWORD(size)
            if api.SetupDiGetDeviceInstanceIdW(handle, ctypes.byref(info), buf, size,
                                               ctypes.byref(required)):
                return buf.value
            if self._last_error() != ERROR_INSUFFICIENT_BUFFER:
                return ""
            size = min(size * 2, 32768)
        return ""


def _decode_string(data: bytes) -> str:
    text = data.decode("utf-16-le", errors="replace")
    return text.split("\x00", 1)[0]


class Win32GpuSource:
    """The native source used by ``WindowsHost.detect_gpus`` once integrated."""

    def __init__(self, api: SetupApi | None = None):
        self.api = api if api is not None else SetupApi()

    def snapshot(self) -> AdapterSnapshot:
        try:
            return self.api.display_adapters()
        except Exception as e:  # noqa: BLE001 - enumeration failure must stay a refusal, not a crash
            return AdapterSnapshot(complete=False, error=f"GPU enumeration failed: {e}")


# Alias with the platform-prefixed name used by the other Windows adapters.
WindowsGpuSource = Win32GpuSource


def parse_pci_id(value: str) -> tuple[int, int] | None:
    """(vendor, device) from a PCI hardware id, or None for a non-PCI id."""
    match = _PCI_ID.search(value or "")
    if match is None:
        return None
    return int(match.group(1), 16), int(match.group(2), 16)


# Common spelling for callers that think in hardware ids.
parse_hardware_id = parse_pci_id


def record_pci_id(record: AdapterRecord) -> tuple[int, int] | None:
    """First PCI vendor/device pair on a record, checking hardware then compatible ids."""
    for value in (*record.hardware_ids, *record.compatible_ids):
        pci = parse_pci_id(value)
        if pci is not None:
            return pci
    return None


def slot_from_location(location_info: str) -> str | None:
    """Linux-style PCI address from SetupAPI's location text, or None if it is not a PCI location."""
    match = _LOCATION.search(location_info or "")
    if match is None:
        return None
    bus, device, function = (int(part) for part in match.groups())
    if not (0 <= bus <= 0xFF and 0 <= device <= 0x1F and 0 <= function <= 0x07):
        return None
    return f"0000:{bus:02x}:{device:02x}.{function}"


# Source and licence of the factual id/name data used to build AMD_PCI_GC.
PCI_IDS_SOURCE = "https://pci-ids.ucw.cz/read/PC/1002 (retrieved 2026-12-01)"
PCI_IDS_LICENSE = "GPL-2.0-or-later OR BSD-3-Clause; compilation of factual data"

# PCI device id (vendor 1002) -> existing CHIPS graphics-core key.
# Source: PCI ID Repository vendor 1002 (retrieved 2026-12-01). A row is added
# only when its chip/family name matches an existing CHIPS row; see the module
# docstring. Unknown ids are deliberately absent.
AMD_PCI_GC: dict[int, tuple[int, int, int]] = {
    # RDNA 4
    0x7550: (12, 0, 1),  # Navi 48 [Radeon RX 9070 / 9070 XT / 9070 GRE]
    0x7551: (12, 0, 1),  # Navi 48 [Radeon AI PRO R9700]
    0x7590: (12, 0, 0),  # Navi 44 [Radeon RX 9050 / 9060 XT]

    # RDNA 3 discrete
    0x7448: (11, 0, 0),  # Navi 31 [Radeon Pro W7900]
    0x7449: (11, 0, 0),  # Navi 31 [Radeon Pro W7800 48GB]
    0x744A: (11, 0, 0),  # Navi 31 [Radeon Pro W7900 Dual Slot]
    0x744B: (11, 0, 0),  # Navi 31 [Radeon Pro W7900D]
    0x744C: (11, 0, 0),  # Navi 31 [Radeon RX 7900 XT / XTX / GRE / 7900M]
    0x745E: (11, 0, 0),  # Navi 31 [Radeon Pro W7800]
    0x7460: (11, 0, 3),  # Navi 32 GL-XL [AMD Radeon PRO V710]
    0x7461: (11, 0, 3),  # Navi 32 [AMD Radeon PRO V710]
    0x7470: (11, 0, 3),  # Navi 32 [Radeon PRO W7700]
    0x747E: (11, 0, 3),  # Navi 32 [Radeon RX 7700 XT / 7800 XT]
    0x7480: (11, 0, 2),  # Navi 33 [Radeon RX 7600 / 7600 XT / ...]
    0x7481: (11, 0, 2),  # Navi 33 [Steam Machine]
    0x7483: (11, 0, 2),  # Navi 33 [Radeon RX 7600M / 7600M XT]
    0x7487: (11, 0, 2),  # Navi 33 [Radeon Graphics]
    0x7489: (11, 0, 2),  # Navi 33 [Radeon Pro W7500]
    0x748B: (11, 0, 2),  # Navi 33 [Radeon Graphics]
    0x7499: (11, 0, 2),  # Navi 33 [Radeon RX 7400 / 7300 / Pro W7400]
    0x749F: (11, 0, 2),  # Navi 33 [Radeon RX 7500]

    # RDNA 3 / 3.5 integrated
    0x15BF: (11, 0, 1),  # Phoenix1 [Radeon 740M / 760M / 780M Graphics]
    0x1900: (11, 0, 1),  # HawkPoint1 [Radeon 760M / 780M Graphics]
    0x15C8: (11, 0, 4),  # Phoenix2 [Radeon 740M Graphics]
    0x1901: (11, 0, 4),  # HawkPoint2 [Radeon 740M Graphics]
    0x150E: (11, 5, 0),  # Strix [Radeon 880M / 890M]
    0x1586: (11, 5, 1),  # Strix Halo [Radeon Graphics / 8050S / 8060S]
    0x1114: (11, 5, 2),  # Krackan [Radeon 840M / 860M Graphics]

    # RDNA 2 discrete
    0x73A1: (10, 3, 0),  # Navi 21 [Radeon Pro V620]
    0x73A2: (10, 3, 0),  # Navi 21 Pro-XTA [Radeon Pro W6900X]
    0x73A3: (10, 3, 0),  # Navi 21 GL-XL [Radeon PRO W6800]
    0x73A5: (10, 3, 0),  # Navi 21 [Radeon RX 6950 XT]
    0x73AB: (10, 3, 0),  # Navi 21 Pro-XLA [Radeon Pro W6800X / W6800X Duo]
    0x73AE: (10, 3, 0),  # Navi 21 [Radeon Pro V620 MxGPU]
    0x73AF: (10, 3, 0),  # Navi 21 [Radeon RX 6900 XT]
    0x73BF: (10, 3, 0),  # Navi 21 [Radeon RX 6800 / 6800 XT / 6900 XT]
    0x73C3: (10, 3, 2),  # Navi 22
    0x73CE: (10, 3, 2),  # Navi 22-XL SRIOV MxGPU
    0x73DF: (10, 3, 2),  # Navi 22 [Radeon RX 6700 / 6700 XT / 6750 XT / ...]
    0x73E0: (10, 3, 4),  # Navi 23
    0x73E1: (10, 3, 4),  # Navi 23 WKS-XM [Radeon PRO W6600M]
    0x73E3: (10, 3, 4),  # Navi 23 WKS-XL [Radeon PRO W6600]
    0x73EF: (10, 3, 4),  # Navi 23 [Radeon RX 6650 XT / 6700S / 6800S]
    0x7421: (10, 3, 5),  # Navi 24 [Radeon PRO W6500M]
    0x7422: (10, 3, 5),  # Navi 24 [Radeon PRO W6400]
    0x7423: (10, 3, 5),  # Navi 24 [Radeon PRO W6300 / W6300M]
    0x7424: (10, 3, 5),  # Navi 24 [Radeon RX 6300]
    0x743F: (10, 3, 5),  # Navi 24 [Radeon RX 6400 / 6500 XT / 6500M]

    # RDNA 2 integrated
    0x163F: (10, 3, 1),  # VanGogh [AMD Custom GPU 0405, Steam Deck LCD]
    0x1681: (10, 3, 3),  # Rembrandt [Radeon 660M / 680M]
    0x13C0: (10, 3, 6),  # Granite Ridge [Radeon 610M]
    0x164E: (10, 3, 6),  # Raphael [Radeon 610M]
    0x1506: (10, 3, 7),  # Mendocino [Radeon 610M]

    # RDNA 1 discrete
    0x7310: (10, 1, 10),  # Navi 10 [Radeon Pro W5700X]
    0x7312: (10, 1, 10),  # Navi 10 [Radeon Pro W5700]
    0x7319: (10, 1, 10),  # Navi 10 [Radeon Pro 5700 XT]
    0x731B: (10, 1, 10),  # Navi 10 [Radeon Pro 5700]
    0x731F: (10, 1, 10),  # Navi 10 [Radeon RX 5600 OEM / 5600 XT / 5700 / 5700 XT]
    0x7340: (10, 1, 1),  # Navi 14 [Radeon RX 5500 / 5500M / Pro 5300 / 5300M / 5500M]
    0x7341: (10, 1, 1),  # Navi 14 [Radeon Pro W5500]
    0x7347: (10, 1, 1),  # Navi 14 [Radeon Pro W5500M]
    0x734F: (10, 1, 1),  # Navi 14 [Radeon Pro W5300M]
    0x7360: (10, 1, 2),  # Navi 12 [Radeon Pro 5600M / V520 / BC-160]
    0x7362: (10, 1, 2),  # Navi 12 [Radeon Pro V520 / V540]
}


def amd_gc(vendor_id: int, device_id: int) -> tuple[int, int, int] | None:
    """The verified CHIPS key for an AMD PCI id, or None for an unknown/non-AMD device."""
    return AMD_PCI_GC.get(device_id) if vendor_id == 0x1002 else None


def _record_key(record: AdapterRecord) -> tuple[str, ...]:
    if record.instance_id:
        return ("id", record.instance_id.casefold())
    if record.location_info:
        return ("loc", record.location_info.casefold())
    return ("hw", *(value.casefold() for value in record.hardware_ids))


def gpus_from_records(records: Iterable[AdapterRecord]) -> list[Gpu]:
    """Adapt raw display records to ``Gpu``; non-PCI and duplicate records are skipped."""
    candidates: list[tuple[str, AdapterRecord, int, int]] = []
    seen_records: set[tuple[str, ...]] = set()
    seen_slots: set[str] = set()
    for record in records:
        pci = record_pci_id(record)
        if pci is None:
            continue
        vendor_id, device_id = pci
        key = _record_key(record)
        if key in seen_records:
            continue
        seen_records.add(key)
        slot = slot_from_location(record.location_info) or record.instance_id or (
            f"pci:{vendor_id:04x}:{device_id:04x}")
        folded = slot.casefold()
        if folded in seen_slots:
            continue
        seen_slots.add(folded)
        candidates.append((slot, record, vendor_id, device_id))

    candidates.sort(key=lambda item: item[0].casefold())
    out: list[Gpu] = []
    for index, (slot, record, vendor_id, device_id) in enumerate(candidates):
        gpu = Gpu(f"card{index}", slot, vendor_id, device_id, record.service or None, False)
        gc = amd_gc(vendor_id, device_id)
        if gc is not None:
            gpu.gc = gc
            gpu.chip, gpu.examples, gpu.detected = CHIPS[gc]
        out.append(gpu)
    return out


def _source(source: GpuSource | Iterable[AdapterRecord] | None) -> GpuSource:
    if source is None:
        return Win32GpuSource()
    if hasattr(source, "snapshot"):
        return source  # type: ignore[return-value]
    return StaticGpuSource(source)  # type: ignore[arg-type]


def snapshot(source: GpuSource | Iterable[AdapterRecord] | None = None) -> GpuSnapshot:
    """Enumerate and adapt. Errors stay in the snapshot and never become a guessed GPU."""
    src = _source(source)
    raw = src.snapshot()
    return GpuSnapshot(gpus_from_records(raw.adapters), raw.complete, raw.error, raw.adapters)


def detect(source: GpuSource | Iterable[AdapterRecord] | None = None) -> list[Gpu]:
    """The ``Host.detect_gpus`` shape: the present GPUs, or [] when enumeration is unavailable."""
    return snapshot(source).gpus


def enumerate_gpus(source: GpuSource | Iterable[AdapterRecord] | None = None) -> list[Gpu]:
    """Explicit alias for callers that prefer a verb."""
    return detect(source)
