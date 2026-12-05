"""
GameStick Studio - Win32 Raw I/O Engine (Nivel Balena)
Acceso directo a dispositivos físicos en Windows mediante ctypes:
- CreateFileW con FILE_FLAG_NO_BUFFERING | FILE_FLAG_WRITE_THROUGH (bypass real de caché RAM)
- FSCTL_LOCK_VOLUME + FSCTL_DISMOUNT_VOLUME (evita Error 5 Access Denied en medio del flasheo)
- IOCTL_STORAGE_EJECT_MEDIA (expulsión limpia por hardware)
- Verificación nativa de privilegios de Administrador (UAC)
"""
import ctypes
import os
import sys
from typing import Iterable, List

IS_WINDOWS = sys.platform == "win32"

# Win32 Access & Share flags
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
OPEN_EXISTING = 3
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

# Bypass Windows OS page cache completely (crucial para verificación real de MicroSD)
FILE_FLAG_NO_BUFFERING = 0x20000000
FILE_FLAG_WRITE_THROUGH = 0x80000000

# Win32 IOCTL control codes
FSCTL_LOCK_VOLUME = 0x00090018
FSCTL_UNLOCK_VOLUME = 0x0009001C
FSCTL_DISMOUNT_VOLUME = 0x00090020
IOCTL_STORAGE_EJECT_MEDIA = 0x002D4808

FILE_BEGIN = 0

PROTECTED_DRIVE_LETTERS = frozenset({"C", "D"})


def is_admin() -> bool:
    """Retorna True si el proceso corre con privilegios de Administrador (UAC en Windows / root en POSIX)."""
    if IS_WINDOWS:
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    return hasattr(os, "geteuid") and os.geteuid() == 0


def parse_safe_volume_letters(letters: str) -> List[str]:
    """Extrae letras de volumen seguras (nunca C ni D)."""
    result: List[str] = []
    if not letters:
        return result
    for raw in letters.split(","):
        let = raw.strip().rstrip(":").upper()
        if len(let) == 1 and let.isalpha() and let not in PROTECTED_DRIVE_LETTERS:
            if let not in result:
                result.append(let)
    return result


def _get_kernel32():
    if not IS_WINDOWS:
        raise OSError("Win32 Raw I/O solo está disponible en Windows.")
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = ctypes.c_void_p
    k32.CreateFileW.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_void_p,
    ]
    k32.DeviceIoControl.restype = ctypes.c_int
    k32.DeviceIoControl.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_void_p,
    ]
    k32.ReadFile.restype = ctypes.c_int
    k32.ReadFile.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_void_p,
    ]
    k32.WriteFile.restype = ctypes.c_int
    k32.WriteFile.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_void_p,
    ]
    k32.SetFilePointerEx.restype = ctypes.c_int
    k32.SetFilePointerEx.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int64,
        ctypes.POINTER(ctypes.c_int64),
        ctypes.c_uint32,
    ]
    k32.FlushFileBuffers.restype = ctypes.c_int
    k32.FlushFileBuffers.argtypes = [ctypes.c_void_p]
    k32.CloseHandle.restype = ctypes.c_int
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    return k32


class VolumeLockGuard:
    """
    Bloquea y desmonta los volúmenes montados de la MicroSD (FSCTL_LOCK_VOLUME + FSCTL_DISMOUNT_VOLUME)
    y mantiene los handles bloqueados hasta terminar el flasheo, igual que balenaEtcher.
    """

    def __init__(self, letters: str):
        self.letters = parse_safe_volume_letters(letters)
        self._handles: List[int] = []
        self._k32 = None

    def __enter__(self) -> "VolumeLockGuard":
        if not IS_WINDOWS or not self.letters:
            return self

        self._k32 = _get_kernel32()
        for letter in self.letters:
            vol_path = f"\\\\.\\{letter}:"
            handle = self._k32.CreateFileW(
                vol_path,
                GENERIC_READ | GENERIC_WRITE,
                FILE_SHARE_READ | FILE_SHARE_WRITE,
                None,
                OPEN_EXISTING,
                0,
                None,
            )
            if handle is None or handle == INVALID_HANDLE_VALUE:
                continue

            bytes_returned = ctypes.c_uint32(0)
            self._k32.DeviceIoControl(handle, FSCTL_LOCK_VOLUME, None, 0, None, 0, ctypes.byref(bytes_returned), None)
            self._k32.DeviceIoControl(handle, FSCTL_DISMOUNT_VOLUME, None, 0, None, 0, ctypes.byref(bytes_returned), None)
            self._handles.append(handle)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self._k32 is not None:
            for handle in self._handles:
                try:
                    bytes_returned = ctypes.c_uint32(0)
                    self._k32.DeviceIoControl(
                        handle, FSCTL_UNLOCK_VOLUME, None, 0, None, 0, ctypes.byref(bytes_returned), None
                    )
                except Exception:
                    pass
                try:
                    self._k32.CloseHandle(handle)
                except Exception:
                    pass
        self._handles.clear()
        return False


class Win32RawDiskHandle:
    """
    Handle de dispositivo físico (\\\\.\\PhysicalDriveN) abierto con
    FILE_FLAG_NO_BUFFERING | FILE_FLAG_WRITE_THROUGH para I/O real sin caché RAM de Windows.
    """

    def __init__(self, device_path: str, write: bool = False):
        self.device_path = device_path
        self.write_mode = write
        self._k32 = _get_kernel32()
        access = (GENERIC_READ | GENERIC_WRITE) if write else GENERIC_READ
        flags = FILE_FLAG_NO_BUFFERING | FILE_FLAG_WRITE_THROUGH

        handle = self._k32.CreateFileW(
            device_path,
            access,
            FILE_SHARE_READ | FILE_SHARE_WRITE,
            None,
            OPEN_EXISTING,
            flags,
            None,
        )
        if handle is None or handle == INVALID_HANDLE_VALUE:
            err = ctypes.get_last_error()
            if err == 5:
                raise PermissionError(
                    f"Acceso denegado a {device_path} (Win32 Error 5). "
                    f"Ejecute GameStick Studio como Administrador y cierre ventanas que usen la MicroSD."
                )
            raise OSError(err, f"No se pudo abrir {device_path} en modo Raw NO_BUFFERING (Win32 Error {err}).")

        self._handle = handle

    def seek(self, offset: int) -> int:
        new_pos = ctypes.c_int64(0)
        ok = self._k32.SetFilePointerEx(self._handle, offset, ctypes.byref(new_pos), FILE_BEGIN)
        if not ok:
            err = ctypes.get_last_error()
            raise OSError(err, f"SetFilePointerEx falló en {self.device_path} (Error {err}).")
        return new_pos.value

    def write(self, data: bytes) -> int:
        if not data:
            return 0
        written = ctypes.c_uint32(0)
        ok = self._k32.WriteFile(self._handle, data, len(data), ctypes.byref(written), None)
        if not ok:
            err = ctypes.get_last_error()
            raise OSError(err, f"WriteFile falló en {self.device_path} (Win32 Error {err}).")
        return written.value

    def read(self, size: int) -> bytes:
        if size <= 0:
            return b""
        buf = ctypes.create_string_buffer(size)
        read_bytes = ctypes.c_uint32(0)
        ok = self._k32.ReadFile(self._handle, buf, size, ctypes.byref(read_bytes), None)
        if not ok:
            err = ctypes.get_last_error()
            raise OSError(err, f"ReadFile falló en {self.device_path} (Win32 Error {err}).")
        return buf.raw[: read_bytes.value]

    def flush(self) -> None:
        self._k32.FlushFileBuffers(self._handle)

    def close(self) -> None:
        if getattr(self, "_handle", None) not in (None, INVALID_HANDLE_VALUE):
            self._k32.CloseHandle(self._handle)
            self._handle = None

    def __enter__(self) -> "Win32RawDiskHandle":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
        return False


def eject_physical_drive(device_path: str) -> bool:
    """Envía IOCTL_STORAGE_EJECT_MEDIA al dispositivo físico para expulsión limpia por hardware."""
    if not IS_WINDOWS:
        return False
    try:
        k32 = _get_kernel32()
        handle = k32.CreateFileW(
            device_path,
            GENERIC_READ,
            FILE_SHARE_READ | FILE_SHARE_WRITE,
            None,
            OPEN_EXISTING,
            0,
            None,
        )
        if handle is None or handle == INVALID_HANDLE_VALUE:
            return False
        try:
            bytes_returned = ctypes.c_uint32(0)
            ok = k32.DeviceIoControl(
                handle, IOCTL_STORAGE_EJECT_MEDIA, None, 0, None, 0, ctypes.byref(bytes_returned), None
            )
            return bool(ok)
        finally:
            k32.CloseHandle(handle)
    except Exception:
        return False
