"""Read-only Windows route change fingerprint. Never chooses or changes a route."""
import ctypes as C
import hashlib
import json
import os
import socket
from threading import Lock

U32=C.c_uint32; U64=C.c_uint64; U8=C.c_uint8; U16=C.c_uint16
# Windows SDK netioapi.h / nldef.h: use native alignment, no volatile padding.
class Sockaddr(C.Union):
    _fields_=[("raw",U8*28),("align",U32*7)]
class Prefix(C.Structure):
    _fields_=[("address",Sockaddr),("length",U8)]
class Route(C.Structure):
    _fields_=[("luid",U64),("index",U32),("destination",Prefix),("next_hop",Sockaddr),("site_prefix",U8),("valid_lifetime",U32),("preferred_lifetime",U32),("metric",U32),("protocol",U32),("loopback",U8),("autoconfigure",U8),("publish",U8),("immortal",U8),("age",U32),("origin",U32)]
class Address(C.Structure):
    _fields_=[("address",Sockaddr),("luid",U64),("index",U32),("prefix_origin",U32),("suffix_origin",U32),("valid_lifetime",U32),("preferred_lifetime",U32),("prefix_length",U8),("skip_as_source",U8),("dad",U32),("scope_id",U32),("created",C.c_int64)]
class Interface(C.Structure):
    _fields_=[("family",U16),("luid",U64),("index",U32),("max_reassembly",U32),("identifier",U64),("min_ra",U32),("max_ra",U32),("flags",U8*9),("router_discovery",U32),("dad_transmits",U32),("base_reachable",U32),("retransmit",U32),("path_mtu_timeout",U32),("link_local_behavior",U32),("link_local_timeout",U32),("zones",U32*16),("site_prefix",U32),("metric",U32),("mtu",U32),("connected",U8),("wake",U8),("neighbor",U8),("router",U8),("reachable",U32),("tx_offload",U8),("rx_offload",U8),("disable_default",U8)]
def sockaddr(a,allow_empty=False):
    raw=bytes(a.raw)
    family=int.from_bytes(raw[:2],"little")
    if family==socket.AF_INET:return (family,raw[4:8].hex(),0)
    if family==socket.AF_INET6:return (family,raw[8:24].hex(),int.from_bytes(raw[24:28],"little"))
    if allow_empty and family==0 and not any(raw):return (0,"",0)
    raise OSError("unsupported address family")
def address_record(r):
    a=sockaddr(r.address)
    if r.prefix_length>(32 if a[0]==socket.AF_INET else 128):raise OSError("invalid address prefix")
    return (r.luid,r.index,a,r.prefix_length,r.skip_as_source,r.dad,r.scope_id,r.created)
def route_record(r):
    d=sockaddr(r.destination.address);n=sockaddr(r.next_hop,True)
    if r.destination.length>(32 if d[0]==socket.AF_INET else 128) or n[0] not in (0,d[0]):raise OSError("invalid route prefix")
    return (r.luid,r.index,d,r.destination.length,n,r.metric,r.protocol,r.loopback,r.origin)
def interface_record(r):
    if r.family not in (socket.AF_INET,socket.AF_INET6):raise OSError("unsupported interface family")
    return (r.family,r.luid,r.index,r.metric,r.connected,r.disable_default,r.flags[2],r.flags[3])
def table(api,name,row,record):
    class Table(C.Structure):
        _fields_=[("count",U32),("first",row)]
    f=getattr(api,name);f.argtypes=[U16,C.POINTER(C.c_void_p)];f.restype=U32
    free=api.FreeMibTable;free.argtypes=[C.c_void_p];free.restype=None
    p=C.c_void_p()
    rc=f(0,C.byref(p)) # AF_UNSPEC = both families, never sends a network request.
    if rc or not p.value:
        if p.value:free(p)
        raise OSError("network table unavailable",int(rc))
    try:
        count=U32.from_address(p.value).value
        if count>8192:raise OSError("network table too large")
        offset=Table.first.offset;size=C.sizeof(row)
        return tuple(record(row.from_address(p.value+offset+i*size)) for i in range(count))
    finally:free(p)
def snapshot():
    if os.name!="nt" or C.sizeof(C.c_void_p)!=8:raise OSError("Windows x64 route tables required")
    # ABI sanity verified against local Windows SDK and actual Windows table reads.
    if tuple(map(C.sizeof,(Sockaddr,Prefix,Route,Address,Interface)))!=(28,32,104,80,168):raise OSError("network table ABI")
    api=C.WinDLL("iphlpapi.dll",use_last_error=True,winmode=0x800)
    return (table(api,"GetUnicastIpAddressTable",Address,address_record),table(api,"GetIpForwardTable2",Route,route_record),table(api,"GetIpInterfaceTable",Interface,interface_record))
def canonical(s):
    # Do not expose addresses to model, logs or UI. Exclude ticking lifetime, age, padding.
    if len(s)!=3 or not all(s):raise OSError("network state unavailable")
    return tuple(tuple(sorted(rows)) for rows in s)
def fingerprint(s):
    return hashlib.sha256(json.dumps(canonical(s),separators=(",",":"),ensure_ascii=True).encode("ascii")).digest()
_lock=Lock()
_last=None
_epoch=0
def _invalid_locked():
    global _last,_epoch
    _last=None
    _epoch+=1
def invalidate():
    """When route/proxy is unreadable, observed old tickets cannot revive."""
    with _lock:_invalid_locked()
def current(proxy_port):
    global _last,_epoch
    # Double-read to reject an observed torn sample. Polling cannot prove between-sample continuity.
    with _lock:
        try:
            first=fingerprint(snapshot());second=fingerprint(snapshot())
            if first!=second:raise OSError("network changed during sample")
            observed=(proxy_port,first)
            if _last!=observed:
                _last=observed
                _epoch+=1
            # Observed A -> B -> A never resurrects a ticket from the initial A.
            return hashlib.sha256(first+_epoch.to_bytes(8,"little")).digest()
        except Exception as exc:
            _invalid_locked()
            raise OSError("network fingerprint unavailable") from exc
