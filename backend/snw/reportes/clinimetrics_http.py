"""Transporte exclusivo para el contrato de CliniMetrics."""
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import ssl
from urllib.parse import urlsplit


def cifrador():
    from cryptography.fernet import Fernet
    base = Path(os.environ["LOCALAPPDATA"]) / "SNW" if os.name == "nt" else Path("/var/lib/snw")
    ruta = base / "config.key"
    if ruta.is_symlink() or not ruta.is_file() or (os.name != "nt" and ruta.stat().st_mode & 0o077):
        raise ValueError("Clave local no disponible")
    return Fernet(ruta.read_bytes().strip())


def validar_url(url):
    u = urlsplit(url)
    if (not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::443)?/?", url) or not u.hostname
            or "." not in u.hostname or u.hostname.endswith(".") or len(url) > 263):
        raise ValueError("Usa el origen HTTPS de CliniMetrics sin rutas ni credenciales.")
    return "https://" + u.hostname


def _direccion(host):
    candidatas = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    for _, _, _, _, destino in candidatas:
        ip = ipaddress.ip_address(destino[0])
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise ValueError("Destino no permitido")
    return candidatas[0][4][0]


class Conexion(http.client.HTTPSConnection):
    def connect(self):
        # Conectar a la dirección ya comprobada, con SNI y certificado del nombre original.
        with socket.create_connection((_direccion(self.host), 443), timeout=5) as sock:
            sock.settimeout(12)
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def peticion(url, contenido=None, token=None):
    host = urlsplit(validar_url(url)).hostname
    cliente = Conexion(host, timeout=12, context=ssl.create_default_context())
    try:
        headers = {"Accept": "application/json"}
        if contenido is not None:
            headers.update(Authorization="Bearer " + token)
            headers["Content-Type"] = "application/json"
        cliente.request("OPTIONS" if contenido is None else "POST", "/api/snw/deliveries",
                        contenido.encode() if contenido else None, headers)
        r = cliente.getresponse()
        if contenido is None:
            return r.status in (200, 204) or (r.status == 405 and "POST" in r.getheader("Allow", ""))
        if r.status == 409:
            motivo = "STALE_SOURCE" if b"STALE_SOURCE" in r.read(16384) else "CONFLICTO"
            return "error", "HTTP 409 " + motivo, None
        if not 200 <= r.status < 300:
            return ("reintento" if r.status in (408,429) or r.status >= 500 else "error",
                    f"HTTP {r.status}", None)
        try:
            data = json.loads(r.read(16385)).get("data")
            estado = data.get("status")
            ident = data.get("id")
            if estado in ("estimated", "duplicate") and type(ident) is int and ident > 0:
                return "sincronizado", None, str(ident)
            if estado == "pending":
                razon = data.get("reason")
                return "revision", razon if razon in ("UNMAPPED","PERIOD_CLOSED","REVIEW_REQUIRED",
                                                       "CATALOG","STALE_SOURCE") else "PENDING", None
        except (ValueError, AttributeError, TypeError):
            pass
        return "error", "RESPUESTA_INVALIDA", None
    finally:
        cliente.close()
