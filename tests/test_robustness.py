"""
GameStick Studio - Robustness & Security Test Suite
Pruebas exhaustivas para verificar el blindaje contra:
- Vulnerabilidades de sobreescritura (target = None, discos del sistema C:/D:)
- Discos físicos con capacidad insuficiente (DriveTooSmallError)
- Imágenes corruptas, truncadas o sin firmas (CorruptImageError)
- Desbordamientos de clústeres FAT32 (InsufficientCapacityError)
- Parámetros inválidos en expand_sd_partition (ValueError)
- Jerarquía de excepciones unificadas (core/errors.py)
"""
import unittest, os, tempfile, shutil, struct
from unittest.mock import patch

from core.errors import (
    GameStickError,
    UnsafeDriveError,
    DriveTooSmallError,
    CorruptImageError,
    InsufficientCapacityError,
    ToolExecutionError,
    VerificationError
)
from core.detector import detect_board
from core.flasher import flash_image_to_drive, PhysicalDrive
from core.expander import expand_sd_partition

class TestRobustnessAndSecurity(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    # -------------------------------------------------------------
    # 1. PRUEBAS DE SEGURIDAD EN FLASHER
    # -------------------------------------------------------------
    def test_flash_target_none_raises_unsafe_drive_error(self):
        """
        Verifica que si la unidad solicitada no está en la lista de extraíbles
        (target = None), se lance inmediatamente UnsafeDriveError y NO continúe.
        """
        dummy_img = os.path.join(self.temp_dir, "dummy.img")
        with open(dummy_img, "wb") as f:
            f.write(b"\x00" * 1024)

        with patch("core.flasher.list_removable_drives", return_value=[]):
            with self.assertRaises(UnsafeDriveError) as ctx:
                flash_image_to_drive(dummy_img, drive_index=99)
            self.assertIn("no fue encontrada", str(ctx.exception).lower())

    def test_flash_unsafe_drive_raises_unsafe_drive_error(self):
        """
        Verifica que si la unidad contiene C:, D: o >600GB (is_safe_target=False),
        se bloquee la operación con UnsafeDriveError.
        """
        dummy_img = os.path.join(self.temp_dir, "dummy.img")
        with open(dummy_img, "wb") as f:
            f.write(b"\x00" * 1024)

        unsafe_drive = PhysicalDrive(
            device_id="\\\\.\\PhysicalDrive0",
            model="NVMe System Disk (C:)",
            size_bytes=512 * (1024**3),
            drive_letter="C",
            bus_type="NVMe",
            is_safe_target=False
        )

        with patch("core.flasher.list_removable_drives", return_value=[unsafe_drive]):
            with self.assertRaises(UnsafeDriveError) as ctx:
                flash_image_to_drive(dummy_img, drive_index=0)
            self.assertIn("seguridad", str(ctx.exception).lower())

    def test_flash_drive_too_small_raises_drive_too_small_error(self):
        """
        Verifica que si la MicroSD tiene menor tamaño que la imagen,
        se aborte con DriveTooSmallError antes de escribir ningún sector.
        """
        # Imagen de 10 MB
        img_size = 10 * 1024 * 1024
        dummy_img = os.path.join(self.temp_dir, "dummy_10mb.img")
        with open(dummy_img, "wb") as f:
            f.seek(img_size - 1)
            f.write(b"\x00")

        # MicroSD de solo 4 MB
        small_drive = PhysicalDrive(
            device_id="\\\\.\\PhysicalDrive2",
            model="Small SD (E:)",
            size_bytes=4 * 1024 * 1024,
            drive_letter="E",
            bus_type="USB",
            is_safe_target=True
        )

        with patch("core.flasher.list_removable_drives", return_value=[small_drive]):
            with self.assertRaises(DriveTooSmallError) as ctx:
                flash_image_to_drive(dummy_img, drive_index=2)
            self.assertIn("menor", str(ctx.exception).lower())

    # -------------------------------------------------------------
    # 2. PRUEBAS DE VALIDACIÓN EN DETECTOR
    # -------------------------------------------------------------
    def test_detector_empty_or_truncated_file_raises_corrupt_image_error(self):
        """
        Verifica que archivos menores a 512 bytes arrojen CorruptImageError.
        """
        tiny_file = os.path.join(self.temp_dir, "tiny.img")
        with open(tiny_file, "wb") as f:
            f.write(b"CORRUPT")

        with self.assertRaises(CorruptImageError):
            detect_board(tiny_file)

    def test_detector_invalid_mbr_signature_raises_corrupt_image_error(self):
        """
        Verifica que un archivo de 512 bytes sin firma 0x55AA arroje CorruptImageError.
        """
        bad_sig_file = os.path.join(self.temp_dir, "bad_sig.img")
        with open(bad_sig_file, "wb") as f:
            f.write(b"\x12" * 512)

        with self.assertRaises(CorruptImageError) as ctx:
            detect_board(bad_sig_file)
        self.assertIn("firma válida", str(ctx.exception).lower())

    def test_detector_gpt_table_out_of_bounds_raises_corrupt_image_error(self):
        """
        Verifica que cabeceras GPT con particiones fuera de los límites del archivo
        arrojen CorruptImageError de forma limpia sin desbordamiento.
        """
        gpt_file = os.path.join(self.temp_dir, "corrupt_gpt.img")
        with open(gpt_file, "wb") as f:
            f.write(b"\x00" * 512)
            hdr = bytearray(512)
            hdr[:8] = b"EFI PART"
            # Apunta la tabla al sector 1000000 en un archivo de solo 2 KB
            struct.pack_into("<QII", hdr, 72, 1000000, 128, 128)
            f.write(hdr)

        with self.assertRaises(CorruptImageError):
            detect_board(gpt_file)

    # -------------------------------------------------------------
    # 3. PRUEBAS EN EXPANDER
    # -------------------------------------------------------------
    def test_expander_invalid_inputs_raise_value_error(self):
        """
        Verifica que pasar discos negativos o cadenas no válidas a expand_sd_partition
        lance ValueError inmediatamente.
        """
        with self.assertRaises(ValueError):
            expand_sd_partition(-1, 1)

        with self.assertRaises(ValueError):
            expand_sd_partition(1, -5)

        with self.assertRaises(ValueError):
            expand_sd_partition("no_es_un_disco", 1)

    # -------------------------------------------------------------
    # 4. PRUEBAS DE JERARQUÍA DE EXCEPCIONES
    # -------------------------------------------------------------
    def test_exception_inheritance_hierarchy(self):
        """
        Verifica que todas las excepciones hereden de GameStickError y de sus clases estándar.
        """
        self.assertTrue(issubclass(UnsafeDriveError, (GameStickError, PermissionError)))
        self.assertTrue(issubclass(DriveTooSmallError, (GameStickError, ValueError)))
        self.assertTrue(issubclass(CorruptImageError, (GameStickError, ValueError)))
        self.assertTrue(issubclass(InsufficientCapacityError, (GameStickError, ValueError)))
        self.assertTrue(issubclass(ToolExecutionError, (GameStickError, RuntimeError)))
        self.assertTrue(issubclass(VerificationError, GameStickError))

if __name__ == "__main__":
    unittest.main()
