from __future__ import annotations

import io
import ipaddress
import socket
from typing import Any

import segno


def _classify_ip(ip_str: str) -> str:
    try:
        ip = ipaddress.ip_address(ip_str)
        # Tailscale CGNAT range 100.64.0.0/10
        if ip in ipaddress.ip_network("100.64.0.0/10"):
            return "Tailscale (Remote / Mobile)"
        if ip.is_private:
            return "Wi-Fi / Local Network"
    except ValueError:
        pass
    return "Network Interface"


def _discover_ipv4_addresses() -> list[str]:
    ips: list[str] = []

    def add_ip(candidate: str) -> None:
        try:
            addr = ipaddress.ip_address(candidate)
            if addr.version != 4 or addr.is_loopback or addr.is_link_local or addr.is_unspecified:
                return
            if candidate not in ips:
                ips.append(candidate)
        except ValueError:
            pass

    # Primary outbound interface IP
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(0.3)
            s.connect(("8.8.8.8", 80))
            add_ip(s.getsockname()[0])
    except Exception:
        pass

    # All host IPv4 addresses
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            add_ip(info[4][0])
    except Exception:
        pass

    return ips


def make_qr_svg(url: str) -> str:
    qr = segno.make(url, error="m")
    buf = io.BytesIO()
    qr.save(buf, kind="svg", scale=5, border=2, dark="#0f172a", light="#ffffff", xmldecl=False)
    return buf.getvalue().decode("utf-8")


def get_network_endpoints(port: int = 8000, public_origin: str | None = None) -> dict[str, Any]:
    endpoints: list[dict[str, str]] = []
    if public_origin:
        clean_origin = public_origin.rstrip("/")
        endpoints.append(
            {
                "ip": clean_origin,
                "label": "Public Deployed Link (Laptop & Mobile)",
                "url": clean_origin,
                "qr_svg": make_qr_svg(clean_origin),
            }
        )

    ips = _discover_ipv4_addresses()
    for idx, ip_str in enumerate(ips):
        url = f"http://{ip_str}:{port}"
        label = _classify_ip(ip_str)
        if idx == 0 and label == "Wi-Fi / Local Network":
            label = "Primary Wi-Fi / LAN (Recommended)"
        endpoints.append(
            {
                "ip": ip_str,
                "label": label,
                "url": url,
                "qr_svg": make_qr_svg(url),
            }
        )
    return {
        "port": port,
        "localhost_url": f"http://127.0.0.1:{port}",
        "public_origin": public_origin or "",
        "endpoints": endpoints,
    }
