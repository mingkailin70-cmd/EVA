"""Isolated P3 resolver: never sends target names to a public DoH service."""
import ipaddress
import socket

FAKE = ipaddress.ip_network("198.18.0.0/15")

def public(ip):
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_loopback
        or ip.is_link_local or getattr(ip, "ipv4_mapped", None))
def resolve(host):
    host = host.rstrip(".").casefold()
    # 文字 IP、私有域名和正常非公网解析不进入公开 DNS 回退。
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        if not public(literal):
            raise ValueError("non_public_destination")
        return [str(literal)]
    if "." not in host or host.rsplit(".", 1)[-1] in {
        "local", "localhost", "lan", "home", "internal", "intranet", "corp", "test", "invalid", "example", "arpa"
    }:
        raise ValueError("non_public_destination")
    addresses = list(dict.fromkeys(ipaddress.ip_address(item[4][0])
        for item in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)))
    if addresses and all(ip in FAKE for ip in addresses):
        raise ValueError("body_fake_ip_use_authorized_browser")
    if not addresses or not all(public(ip) for ip in addresses):
        raise ValueError("non_public_destination")
    return [str(ip) for ip in addresses]
