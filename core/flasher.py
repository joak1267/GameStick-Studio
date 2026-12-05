import csv
import hashlib
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from core.errors import (
    DriveTooSmallError,
    ToolExecutionError,
    UnsafeDriveError,
    VerificationError,
)
from core.image_stream import SECTOR_SIZE, StreamingImageSource
from core.win32_raw_io import (
    IS_WINDOWS,
    VolumeLockGuard,
    Win32RawDiskHandle,
    eject_physical_drive,
)

# Re-exportar para compatibilidad con código existente
__all__ = [
    "VerificationError",
    "UnsafeDriveError",
    "DriveTooSmallError",
    "ToolExecutionError",
    "PhysicalDrive",
    "WriteHashManifest",
    "list_removable_drives",
    "verify_drive_data",
    "verify_drive_with_manifest",
    "flash_image_to_drive",
    "flash_image_to_multiple_drives",
    "dismount_and_eject_drive",
]


@dataclass
class WriteHashManifest:
    """Manifiesto de hashes calculados al vuelo durante la fase de escritura (verificación 1-pasada estilo Balena)."""

    total_bytes: int = 0
    global_sha256: str = ""
    chunk_hashes: List[Tuple[int, int, str]] = field(default_factory=list)


class PhysicalDrive:
    def __init__(self, device_id, model, size_bytes, drive_letter, bus_type, is_safe_target=True):
        self.device_id = device_id
        self.drive_index = int(re.search(r"\d+$", device_id).group()) if re.search(r"\d+$", device_id) else -1
        self.model = model
        self.size_bytes = size_bytes
        self.size_gb = round(size_bytes / (1024**3), 2)
        self.drive_letter = drive_letter
        self.bus_type = bus_type
        self.is_safe_target = is_safe_target


def dismount_and_eject_drive(drive_index, letters=""):
    """
    Desmonta los volúmenes y expulsa por hardware la MicroSD para evitar
    que Windows muestre la alerta 'Debe formatear el disco'.
    """
    for letter in letters.split(","):
        let = letter.strip().rstrip(":")
        if let and len(let) == 1 and let.upper() not in ["C", "D"]:
            try:
                subprocess.run(
                    [
                        "powershell",
                        "-NoProfile",
                        "-Command",
                        f"Get-Volume -DriveLetter {let} | Dismount-Volume -Confirm:$false",
                    ],
                    capture_output=True,
                    creationflags=0x08000000 if IS_WINDOWS else 0,
                    timeout=10,
                )
            except Exception:
                pass

    if IS_WINDOWS and isinstance(drive_index, int) and drive_index >= 0:
        eject_physical_drive(f"\\\\.\\PhysicalDrive{drive_index}")


def list_removable_drives():
    ps_script = """
    $drives = @()
    Get-Disk | Where-Object { $_.BusType -eq 'USB' -or $_.BusType -eq 'SD' } | ForEach-Object {
        $disk = $_
        $letters = (Get-Partition -DiskNumber $disk.Number -ErrorAction SilentlyContinue | Where-Object DriveLetter | Select-Object -ExpandProperty DriveLetter) -join ','
        $drives += [PSCustomObject]@{
            Number = $disk.Number
            Model = $disk.FriendlyName
            Size = $disk.Size
            Bus = $disk.BusType
            Letters = $letters
        }
    }
    $drives | ConvertTo-Csv -NoTypeInformation
    """

    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            check=True,
            creationflags=0x08000000 if IS_WINDOWS else 0,
            timeout=15,
        )
    except Exception as e:
        print(f"Error al consultar discos: {e}")
        return []

    lines = [l.strip() for l in res.stdout.strip().splitlines() if l.strip()]
    if len(lines) <= 1:
        return []

    reader = csv.DictReader(lines)
    drives = []
    for row in reader:
        try:
            num = int(row.get("Number", -1))
            model = row.get("Model", "Dispositivo USB")
            sz = int(row.get("Size", 0))
            bus = row.get("Bus", "USB")
            letters = row.get("Letters", "").upper()
            letter_str = f"({letters}:)" if letters else ""

            # SAFEGUARD: Bloquear C:, D: o discos de más de 600 GB
            is_safe = True
            letters_list = [l.strip() for l in letters.split(",") if l.strip()]
            if "C" in letters_list or "D" in letters_list or sz > (600 * 1024**3):
                is_safe = False

            dev_id = f"\\\\.\\PhysicalDrive{num}"
            drives.append(
                PhysicalDrive(dev_id, f"{model} {letter_str}".strip(), sz, letters, bus, is_safe_target=is_safe)
            )
        except Exception:
            continue

    return drives


def _open_drive_handle(drive_target, write: bool = False):
    """Abre un handle raw bypass-cache en Win32 cuando es PhysicalDrive, o fallback estándar para mocks/archivos."""
    if not isinstance(drive_target, str):
        return drive_target, False

    if IS_WINDOWS and drive_target.startswith("\\\\.\\PhysicalDrive"):
        return Win32RawDiskHandle(drive_target, write=write), True

    mode = "r+b" if write else "rb"
    return open(drive_target, mode, buffering=0), True


def verify_drive_with_manifest(
    drive_target,
    manifest: WriteHashManifest,
    progress_callback=None,
    cancel_event=None,
) -> str:
    """
    Verificación 1-pasada estilo balenaEtcher: lee SOLO la MicroSD física (con bypass de caché RAM)
    y compara el SHA-256 de cada bloque + SHA-256 global contra el manifiesto generado al grabar.
    """
    t0 = time.time()
    total_verified = 0
    total_bytes = manifest.total_bytes
    drive_hasher = hashlib.sha256()

    f_drive, should_close = _open_drive_handle(drive_target, write=False)
    try:
        if hasattr(f_drive, "seek"):
            f_drive.seek(0)

        last_report = 0.0
        for offset, expected_len, expected_chunk_sha in manifest.chunk_hashes:
            if cancel_event and cancel_event.is_set():
                raise InterruptedError("Operación cancelada por el usuario.")

            chunk_drive = f_drive.read(expected_len)
            if len(chunk_drive) != expected_len:
                raise VerificationError(
                    f"Fin inesperado de lectura en byte {offset}. "
                    f"Esperados: {expected_len}, Leídos del disco: {len(chunk_drive)}."
                )

            actual_chunk_sha = hashlib.sha256(chunk_drive).hexdigest()
            if actual_chunk_sha != expected_chunk_sha:
                bad_sector = offset // SECTOR_SIZE
                raise VerificationError(
                    f"Error de verificación en bloque iniciando en sector {bad_sector} (byte {offset}). "
                    f"SHA-256 esperado={expected_chunk_sha[:12]}... leído={actual_chunk_sha[:12]}... "
                    f"Causa probable: MicroSD dañada, falsa capacidad (fake SD) o sectores defectuosos."
                )

            drive_hasher.update(chunk_drive)
            total_verified += len(chunk_drive)

            now = time.time()
            if progress_callback and (now - last_report >= 0.1 or total_verified == total_bytes):
                last_report = now
                elapsed = max(0.05, now - t0)
                speed_mb = (total_verified / (1024 * 1024)) / elapsed
                pct = (total_verified / total_bytes) * 100 if total_bytes > 0 else 100.0
                rem_bytes = max(0, total_bytes - total_verified)
                eta_s = rem_bytes / (speed_mb * 1024 * 1024) if speed_mb > 0 else 0
                progress_callback(
                    "verify", pct, speed_mb, total_verified, total_bytes, eta_s, "Verificando sectores físicos..."
                )
    finally:
        if should_close:
            f_drive.close()

    sha_drive = drive_hasher.hexdigest()
    if manifest.global_sha256 and sha_drive != manifest.global_sha256:
        raise VerificationError(
            f"Discrepancia en checksum SHA-256 global: Imagen={manifest.global_sha256[:12]}... "
            f"MicroSD={sha_drive[:12]}..."
        )

    return sha_drive


def verify_drive_data(
    image_path,
    drive_target,
    total_bytes,
    chunk_sz=2 * 1024 * 1024,
    progress_callback=None,
    cancel_event=None,
):
    """
    Verifica sector por sector que los datos en la MicroSD coincidan exactamente
    con el archivo de imagen de origen, con cálculo de velocidad MB/s y ETA en segundos.
    """
    t0 = time.time()
    total_verified = 0
    img_hasher = hashlib.sha256()
    drive_hasher = hashlib.sha256()

    f_drive, should_close_drive = _open_drive_handle(drive_target, write=False)
    f_img = open(image_path, "rb") if isinstance(image_path, str) else image_path
    should_close_img = isinstance(image_path, str)

    try:
        if hasattr(f_drive, "seek"):
            f_drive.seek(0)
        if hasattr(f_img, "seek"):
            f_img.seek(0)

        last_report = 0.0
        while total_verified < total_bytes:
            if cancel_event and cancel_event.is_set():
                raise InterruptedError("Operación cancelada por el usuario.")

            bytes_to_read = min(chunk_sz, total_bytes - total_verified)
            chunk_img = f_img.read(bytes_to_read)
            chunk_drive = f_drive.read(bytes_to_read)

            if len(chunk_img) != bytes_to_read or len(chunk_drive) != bytes_to_read:
                raise VerificationError(
                    f"Fin inesperado de lectura en byte {total_verified}. "
                    f"Esperados: {bytes_to_read}, Leídos del disco: {len(chunk_drive)}."
                )

            if chunk_img != chunk_drive:
                for i in range(len(chunk_img)):
                    if chunk_img[i] != chunk_drive[i]:
                        bad_offset = total_verified + i
                        bad_sector = bad_offset // SECTOR_SIZE
                        raise VerificationError(
                            f"Error de verificación en sector {bad_sector} (byte {bad_offset}). "
                            f"Los datos grabados en la MicroSD no coinciden con la imagen original. "
                            f"Causa probable: Tarjeta MicroSD dañada, falsa capacidad (fake SD) o sectores defectuosos."
                        )

            img_hasher.update(chunk_img)
            drive_hasher.update(chunk_drive)
            total_verified += len(chunk_drive)

            now = time.time()
            if progress_callback and (now - last_report >= 0.1 or total_verified == total_bytes):
                last_report = now
                elapsed = max(0.05, now - t0)
                speed_mb = (total_verified / (1024 * 1024)) / elapsed
                pct = (total_verified / total_bytes) * 100
                rem_bytes = max(0, total_bytes - total_verified)
                eta_s = rem_bytes / (speed_mb * 1024 * 1024) if speed_mb > 0 else 0
                progress_callback(
                    "verify", pct, speed_mb, total_verified, total_bytes, eta_s, "Verificando sectores leídos..."
                )

    finally:
        if should_close_drive:
            f_drive.close()
        if should_close_img:
            f_img.close()

    sha_img = img_hasher.hexdigest()
    sha_drive = drive_hasher.hexdigest()

    if sha_img != sha_drive:
        raise VerificationError(
            f"Discrepancia en checksum SHA-256 global: Imagen={sha_img[:12]}... MicroSD={sha_drive[:12]}..."
        )

    return sha_drive


def flash_image_to_drive(image_path, drive_index, verify=True, progress_callback=None, cancel_event=None):
    """
    Flashea una imagen (.img, .gz, .xz, .bz2, .zip) en la unidad seleccionada usando:
    - Bloqueo exclusivo Win32 (FSCTL_LOCK_VOLUME + FSCTL_DISMOUNT_VOLUME)
    - Escritura y verificación directa sin caché RAM (FILE_FLAG_NO_BUFFERING | FILE_FLAG_WRITE_THROUGH)
    - Hasheo SHA-256 en 1 pasada durante escritura + verificación física por bloques
    """
    if not os.path.exists(image_path):
        raise FileNotFoundError(f"Imagen no encontrada: {image_path}")

    drives = list_removable_drives()
    target = next((d for d in drives if d.drive_index == drive_index), None)

    # SAFEGUARD CRÍTICO 1: Unidad no encontrada en dispositivos extraíbles válidos
    if target is None:
        raise UnsafeDriveError(
            f"Operación bloqueada por seguridad: La unidad física {drive_index} no fue encontrada "
            f"entre los dispositivos extraíbles USB/SD reconocidos por el sistema. "
            f"Se abortó la operación para proteger unidades no extraíbles o del sistema."
        )

    # SAFEGUARD CRÍTICO 2: Unidad marcada como no segura (C:, D: o >600 GB)
    if not target.is_safe_target:
        raise UnsafeDriveError(
            f"Operación bloqueada por seguridad: La unidad '{target.model}' contiene particiones del sistema "
            f"o datos protegidos (C: o D:, o >600 GB)."
        )

    with StreamingImageSource(image_path) as probe_src:
        estimated_sz = probe_src.estimated_uncompressed_size or os.path.getsize(image_path)

    # SAFEGUARD CRÍTICO 3: Capacidad de la MicroSD insuficiente
    if target.size_bytes > 0 and target.size_bytes < estimated_sz:
        raise DriveTooSmallError(
            f"La unidad seleccionada '{target.model}' tiene una capacidad de {target.size_gb} GB, "
            f"la cual es menor que el tamaño de la imagen a grabar ({round(estimated_sz / (1024**3), 2)} GB)."
        )

    target_drive_path = f"\\\\.\\PhysicalDrive{drive_index}"

    clean_script = f"select disk {drive_index}\noffline disk\nonline disk\nattributes disk clear readonly\n"
    try:
        subprocess.run(
            ["diskpart"],
            input=clean_script,
            text=True,
            capture_output=True,
            creationflags=0x08000000 if IS_WINDOWS else 0,
            timeout=30,
        )
    except subprocess.TimeoutExpired:
        raise ToolExecutionError(f"Tiempo de espera agotado al preparar el disco {drive_index} con diskpart.")

    chunk_sz = 2 * 1024 * 1024
    total_written = 0
    t0 = time.time()
    last_report = 0.0
    global_hasher = hashlib.sha256()
    manifest = WriteHashManifest()

    if progress_callback:
        progress_callback("write", 0, 0, 0, estimated_sz, 0, "Bloqueando volumen e iniciando grabación...")

    with VolumeLockGuard(target.drive_letter if target else ""):
        try:
            f_out, should_close_out = _open_drive_handle(target_drive_path, write=True)
        except PermissionError as pe:
            raise PermissionError(
                f"Acceso denegado a la unidad física {target_drive_path}. "
                f"Asegúrese de ejecutar GameStick Studio como Administrador y de que ninguna aplicación esté utilizando la unidad."
            ) from pe

        try:
            with StreamingImageSource(image_path) as img_src:
                for chunk, _raw_len in img_src.iter_chunks(chunk_size=chunk_sz, sector_align=True):
                    if cancel_event and cancel_event.is_set():
                        raise InterruptedError("Operación cancelada por el usuario.")

                    chunk_offset = total_written
                    f_out.write(chunk)
                    total_written += len(chunk)

                    if verify:
                        chunk_sha = hashlib.sha256(chunk).hexdigest()
                        manifest.chunk_hashes.append((chunk_offset, len(chunk), chunk_sha))
                        global_hasher.update(chunk)

                    now = time.time()
                    denom = max(estimated_sz, total_written, 1)
                    if progress_callback and (now - last_report >= 0.1 or total_written >= estimated_sz):
                        last_report = now
                        elapsed = max(0.05, now - t0)
                        speed_mb = (total_written / (1024 * 1024)) / elapsed
                        pct = min(99.9, (total_written / denom) * 100)
                        rem_bytes = max(0, denom - total_written)
                        eta_s = rem_bytes / (speed_mb * 1024 * 1024) if speed_mb > 0 else 0
                        progress_callback(
                            "write",
                            pct,
                            speed_mb,
                            total_written,
                            denom,
                            eta_s,
                            f"Grabando sectores ({img_src.format.upper()}) en MicroSD...",
                        )

                f_out.flush()
        finally:
            if should_close_out:
                f_out.close()

        manifest.total_bytes = total_written
        manifest.global_sha256 = global_hasher.hexdigest()

        if verify:
            if progress_callback:
                progress_callback("verify", 0, 0, 0, total_written, 0, "Verificando sectores físicos (sin caché RAM)...")
            sha = verify_drive_with_manifest(
                target_drive_path,
                manifest,
                progress_callback=progress_callback,
                cancel_event=cancel_event,
            )
            if progress_callback:
                progress_callback(
                    "done", 100, 0, total_written, total_written, 0, f"¡Verificación 100% exitosa! SHA-256: {sha[:16]}..."
                )
            try:
                dismount_and_eject_drive(drive_index, target.drive_letter if target else "")
            except Exception:
                pass
            return sha

        if progress_callback:
            progress_callback("done", 100, 0, total_written, total_written, 0, "Grabación completada sin verificación.")
        try:
            dismount_and_eject_drive(drive_index, target.drive_letter if target else "")
        except Exception:
            pass
        return True


def flash_image_to_multiple_drives(
    image_path: str,
    drive_indices: List[int],
    verify: bool = True,
    progress_callback=None,
    cancel_event=None,
    max_workers: Optional[int] = None,
) -> Dict[int, Dict[str, object]]:
    """
    Flashea la misma imagen en múltiples MicroSDs en paralelo (estilo balenaEtcher multi-drive),
    aislando errores por unidad para que una tarjeta fallada no arruine las demás.
    """
    unique_indices = list(dict.fromkeys(drive_indices))
    if not unique_indices:
        raise ValueError("Debe especificar al menos una unidad física para flashear.")

    results: Dict[int, Dict[str, object]] = {}
    workers = max_workers or min(len(unique_indices), 4)

    def _run_one(idx: int):
        def _wrapped_cb(phase, pct, speed_mb, done_b, total_b, eta_s, msg):
            if progress_callback:
                progress_callback(idx, phase, pct, speed_mb, done_b, total_b, eta_s, msg)

        return flash_image_to_drive(
            image_path=image_path,
            drive_index=idx,
            verify=verify,
            progress_callback=_wrapped_cb if progress_callback else None,
            cancel_event=cancel_event,
        )

    with ThreadPoolExecutor(max_workers=workers) as executor:
        future_map = {executor.submit(_run_one, idx): idx for idx in unique_indices}
        for fut in as_completed(future_map):
            idx = future_map[fut]
            try:
                res = fut.result()
                results[idx] = {"success": True, "result": res, "error": None}
            except Exception as exc:
                results[idx] = {"success": False, "result": None, "error": str(exc)}

    return results
