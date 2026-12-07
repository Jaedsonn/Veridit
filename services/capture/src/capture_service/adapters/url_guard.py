"""Proteção contra SSRF (#29): só capturamos sites da internet pública

O worker abre a URL num navegador dentro da rede interna. Sem esta checagem, um pedido para
http://169.254.169.254/ (metadados de nuvem), http://localhost:8000 ou http://mysql:3306
leria serviços internos e os guardaria numa "prova". A checagem roda no pedido e de novo no
worker, porque o DNS pode mudar entre os dois (DNS rebinding).
"""

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

from capture_service.domain import BlockedUrlError

Resolver = Callable[[str, int], Awaitable[list[str]]]
IpAddress = ipaddress.IPv4Address | ipaddress.IPv6Address


async def system_resolver(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(
        host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP
    )
    return [str(info[4][0]) for info in infos]


def _is_public(ip: IpAddress) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    # is_global já exclui loopback, privado, link-local (169.254/16, metadados) e reservado
    return ip.is_global and not ip.is_multicast


class DnsUrlGuard:
    def __init__(self, resolver: Resolver = system_resolver) -> None:
        self._resolver = resolver

    async def ensure_public(self, url: str) -> None:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise BlockedUrlError("Use um endereço http ou https.")
        if parts.username or parts.password:
            raise BlockedUrlError("O endereço não pode ter usuário e senha.")
        try:
            port = parts.port or (443 if parts.scheme == "https" else 80)
        except ValueError:
            raise BlockedUrlError("Porta inválida no endereço.") from None

        host = parts.hostname
        try:
            literal = ipaddress.ip_address(host)
        except ValueError:
            literal = None
        if literal is not None:
            addresses: list[IpAddress] = [literal]
        else:
            try:
                resolved = await self._resolver(host, port)
            except (OSError, UnicodeError):
                raise BlockedUrlError("Não foi possível encontrar este endereço.") from None
            addresses = [ipaddress.ip_address(a.split("%")[0]) for a in resolved]
        # Todos os IPs precisam ser públicos: um único privado basta para o navegador ir lá
        if not addresses or not all(_is_public(a) for a in addresses):
            raise BlockedUrlError()
