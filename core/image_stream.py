"""
GameStick Studio - Streaming Image Reader (Nivel Balena)
Soporta lectura directa por streaming sin descomprimir en disco para:
- Raw (.img, .bin, .iso)
- Gzip (.img.gz, .gz)
- XZ / LZMA (.img.xz, .xz)
- Bzip2 (.img.bz2, .bz2)
- ZIP (.zip conteniendo una imagen .img/.bin/.iso)
Incluye detección por magic bytes y alineación estricta a sectores de 512 bytes.
"""
import bz2
import gzip
import lzma
import os
import struct
import zipfile
from typing import Iterator, Optional, Tuple

SECTOR_SIZE = 512

IMAGE_EXTENSIONS = (".img", ".bin", ".iso", ".raw")


def detect_image_format(image_path: str) -> str:
    """Detecta el formato real del archivo leyendo sus magic bytes."""
    with open(image_path, "rb") as f:
        magic = f.read(6)

    if magic.startswith(b"\x1f\x8b"):
        return "gzip"
    if magic.startswith(b"\xfd\x37\x7a\x58\x5a\x00"):
        return "xz"
    if magic.startswith(b"BZh"):
        return "bz2"
    if magic.startswith(b"PK\x03\x04"):
        return "zip"
    return "raw"


def align_to_sector(data: bytes, sector_size: int = SECTOR_SIZE) -> bytes:
    """Rellena con ceros el bloque final para que sea múltiplo exacto de 512 bytes (requerido por NO_BUFFERING)."""
    rem = len(data) % sector_size
    if rem == 0:
        return data
    return data + (b"\x00" * (sector_size - rem))


class StreamingImageSource:
    """
    Context manager que expone un stream binario secuencial de una imagen
    (comprimida o raw) sin escribir archivos temporales gigantes en disco.
    """

    def __init__(self, image_path: str):
        if not os.path.exists(image_path):
            raise FileNotFoundError(f"Imagen no encontrada: {image_path}")
        self.image_path = image_path
        self.format = detect_image_format(image_path)
        self.compressed_size = os.path.getsize(image_path)
        self.estimated_uncompressed_size: Optional[int] = None
        self.inner_name: Optional[str] = None
        self._zip_archive: Optional[zipfile.ZipFile] = None
        self._stream = None

    def _estimate_gzip_size(self) -> Optional[int]:
        """Lee el trailer ISIZE (últimos 4 bytes) de un .gz (válido para archivos <4GB; estimado si >=4GB)."""
        try:
            with open(self.image_path, "rb") as f:
                f.seek(-4, os.SEEK_END)
                isize = struct.unpack("<I", f.read(4))[0]
                if isize >= self.compressed_size:
                    return isize
        except Exception:
            pass
        return None

    def __enter__(self) -> "StreamingImageSource":
        if self.format == "raw":
            self._stream = open(self.image_path, "rb")
            self.estimated_uncompressed_size = self.compressed_size
        elif self.format == "gzip":
            self._stream = gzip.open(self.image_path, "rb")
            self.estimated_uncompressed_size = self._estimate_gzip_size()
        elif self.format == "xz":
            self._stream = lzma.open(self.image_path, "rb")
            self.estimated_uncompressed_size = None
        elif self.format == "bz2":
            self._stream = bz2.open(self.image_path, "rb")
            self.estimated_uncompressed_size = None
        elif self.format == "zip":
            zf = zipfile.ZipFile(self.image_path, "r")
            self._zip_archive = zf
            members = [m for m in zf.infolist() if not m.is_dir()]
            if not members:
                zf.close()
                raise ValueError(f"El archivo ZIP '{os.path.basename(self.image_path)}' no contiene archivos.")
            # Preferir archivo con extensión de imagen; si no, el de mayor tamaño
            img_members = [m for m in members if m.filename.lower().endswith(IMAGE_EXTENSIONS)]
            chosen = max(img_members or members, key=lambda m: m.file_size)
            self.inner_name = chosen.filename
            self.estimated_uncompressed_size = chosen.file_size
            self._stream = zf.open(chosen, "r")
        else:
            raise ValueError(f"Formato de imagen no soportado: {self.format}")
        return self

    def iter_chunks(self, chunk_size: int = 2 * 1024 * 1024, sector_align: bool = True) -> Iterator[Tuple[bytes, int]]:
        """
        Genera tuplas (chunk_bytes, raw_unpadded_len).
        Asegura que cada bloque entregado sea de tamaño exacto `chunk_size` salvo el último,
        y opcionalmente alinea el último bloque a `SECTOR_SIZE` (512 bytes).
        """
        if self._stream is None:
            raise RuntimeError("StreamingImageSource debe usarse dentro de un bloque 'with'.")

        if chunk_size % SECTOR_SIZE != 0:
            raise ValueError(f"chunk_size ({chunk_size}) debe ser múltiplo de {SECTOR_SIZE}.")

        buf = bytearray()
        while True:
            piece = self._stream.read(chunk_size - len(buf))
            if not piece:
                break
            buf.extend(piece)
            if len(buf) == chunk_size:
                yield bytes(buf), chunk_size
                buf.clear()

        if buf:
            raw_len = len(buf)
            final_chunk = align_to_sector(bytes(buf)) if sector_align else bytes(buf)
            yield final_chunk, raw_len

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self._stream is not None:
            try:
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        if self._zip_archive is not None:
            try:
                self._zip_archive.close()
            except Exception:
                pass
            self._zip_archive = None
        return False
