"""Protección de credenciales locales. Conserva los formatos DPAPI y Fernet existentes."""
import ctypes
import os
import stat
from ctypes import wintypes
from pathlib import Path


WINDOWS = os.name == "nt"


class Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]


def dpapi(data, decrypt=False):
    if os.name != "nt":
        raise RuntimeError("Las credenciales de esta instalación requieren Windows DPAPI")
    buf = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.addressof(buf))
    dest = Blob()
    crypt = ctypes.windll.crypt32
    transform = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    if not transform(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(dest)):
        raise RuntimeError("No se pudo acceder al secreto con la cuenta de Windows del servicio")
    try:
        return ctypes.string_at(dest.data, dest.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(dest.data))


def fernet_cipher():
    from cryptography.fernet import Fernet

    name = os.getenv("CF_MASTER_KEY_FILE") or os.getenv("CF_GMAIL_KEY_FILE")
    if not name:
        raise RuntimeError("Falta la ruta a la clave de CliniMetrics")
    key = Path(name)
    if not key.is_absolute():
        raise RuntimeError("La ruta de la clave debe ser absoluta")
    with key.open("rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
            raise RuntimeError("La clave debe ser un archivo privado (0600 o 0400)")
        return Fernet(stream.read(128).strip())


def crypt(raw, decrypt=False):
    if WINDOWS:
        return dpapi(raw, decrypt)
    try:
        cipher = fernet_cipher()
        return cipher.decrypt(raw) if decrypt else cipher.encrypt(raw)
    except Exception:
        raise RuntimeError("No se pudo usar la clave privada de CliniMetrics. Comprueba la ruta, permisos y origen de los datos.") from None
