"""AMD ADL2 FreeSync gaming-state query, exact Windows display-name match only.

ABI and gaming bit (0x4): GPUOpen display-library include/adl_structures.h,
adl_defines.h and ADL2_Display_FreeSyncState_Get. Only getter functions are bound.
Ambiguous clone/MST mappings return Unknown.
"""
import ctypes as c
from pathlib import Path
import os

class Adapter(c.Structure):
    _fields_ = [("size", c.c_int), ("index", c.c_int), ("udid", c.c_char*256),
                ("bus", c.c_int), ("device", c.c_int), ("function", c.c_int),
                ("vendor", c.c_int), ("name", c.c_char*256), ("display", c.c_char*256),
                ("present", c.c_int), ("exist", c.c_int), ("path", c.c_char*256),
                ("path_ext", c.c_char*256), ("pnp", c.c_char*256), ("os_index", c.c_int)]

class DisplayID(c.Structure):
    _fields_ = [(n, c.c_int) for n in ("logical", "physical", "adapter", "physical_adapter")]

class DisplayInfo(c.Structure):
    _fields_ = [("id", DisplayID), ("controller", c.c_int),
                ("name", c.c_char*256), ("manufacturer", c.c_char*256),
                *[(n, c.c_int) for n in ("type", "output", "connector", "mask", "value")]]

def _check(code):
    if code != 0:
        raise OSError(f"ADL returned {code}")

def freesync(display_name):
    try:
        return _query(display_name)
    except (OSError, AttributeError, ValueError) as exc:
        return None, f"AMD FreeSync enabled state unknown: {exc}"

def _query(display_name):
    dll = c.CDLL(str(Path(os.environ.get("SystemRoot", "C:/Windows"))/"System32/atiadlxx.dll"))
    allocations = []
    @c.CFUNCTYPE(c.c_void_p, c.c_int)
    def allocate(size):
        if not 0 < size <= 16*1024*1024:
            return None
        buf = c.create_string_buffer(size)
        allocations.append(buf)
        return c.addressof(buf)
    def bind(name, *args):
        fn = getattr(dll, name)
        fn.argtypes = args
        fn.restype = c.c_int
        return fn
    ptr = c.POINTER(c.c_int)
    create = bind("ADL2_Main_Control_Create", type(allocate), c.c_int, c.POINTER(c.c_void_p))
    destroy = bind("ADL2_Main_Control_Destroy", c.c_void_p)
    count_get = bind("ADL2_Adapter_NumberOfAdapters_Get", c.c_void_p, ptr)
    info_get = bind("ADL2_Adapter_AdapterInfo_Get", c.c_void_p, c.POINTER(Adapter), c.c_int)
    display_get = bind("ADL2_Display_DisplayInfo_Get", c.c_void_p, c.c_int, ptr,
                       c.POINTER(c.POINTER(DisplayInfo)), c.c_int)
    state_get = bind("ADL2_Display_FreeSyncState_Get", c.c_void_p, c.c_int, c.c_int, ptr, ptr, ptr, ptr)
    context = c.c_void_p()
    _check(create(allocate, 1, c.byref(context)))
    try:
        count = c.c_int()
        _check(count_get(context, c.byref(count)))
        if not 0 < count.value <= 128:
            raise ValueError("invalid adapter count")
        adapters = (Adapter*count.value)()
        for a in adapters:
            a.size = c.sizeof(Adapter)
        _check(info_get(context, adapters, c.sizeof(adapters)))
        matches = []
        for a in adapters:
            if not a.present or a.vendor not in (1002, 0x1002):
                continue
            if a.display.decode("ascii", errors="replace").casefold() != display_name.casefold():
                continue
            n = c.c_int()
            info = c.POINTER(DisplayInfo)()
            _check(display_get(context, a.index, c.byref(n), c.byref(info), 0))
            if not 0 <= n.value <= 128:
                raise ValueError("invalid display count")
            active = [info[i] for i in range(n.value) if info[i].value & 3 == 3]
            if len(active) != 1:
                raise ValueError("display mapping ambiguous (clone/MST)")
            matches.append((a.index, active[0].id.logical))
        if len(set(matches)) != 1:
            raise ValueError("no unique AMD driver mapping for selected display")
        adapter, index = matches[0]
        current, default, low, high = (c.c_int() for _ in range(4))
        _check(state_get(context, adapter, index, c.byref(current), c.byref(default),
                         c.byref(low), c.byref(high)))
        return bool(current.value & 4), f"AMD ADL2 gaming state, adapter {adapter}, display {index}"
    finally:
        destroy(context)
