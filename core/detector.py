"""
GameStick Studio - Universal Board & Partition Detector
Analiza cualquier imagen .img y clasifica:
- Familia de SoC (Allwinner, Rockchip, Amlogic, etc.)
- Esquema de partición (MBR vs GPT)
- Sistema de archivos de usuario (FAT32 vs exFAT)
- Base de datos de juegos (.pl vs SQLite .db vs XML)
Validaciones estrictas para rechazar archivos corruptos o truncados.
"""
import struct, os, uuid
from core.errors import CorruptImageError

class BoardInfo:
    def __init__(self):
        self.soc_family = "Unknown"
        self.board_name = "Generic GameStick"
        self.partition_scheme = "Unknown"  # "MBR" or "GPT"
        self.boot_protection_sectors = 0    # Cantidad de sectores intocables
        self.userdata_start_lba = 0
        self.userdata_fs_type = "Unknown"  # "FAT32", "exFAT", "ext4"
        self.database_type = "Unknown"     # "playlist_pl", "sqlite_db", "emuelec_xml"
        self.details = {}

def detect_board(image_path):
    if not os.path.exists(image_path):
        raise FileNotFoundError(f"No existe el archivo: {image_path}")
        
    info = BoardInfo()
    file_sz = os.path.getsize(image_path)
    
    # Validación 1: Tamaño mínimo de cabecera
    if file_sz < 512:
        raise CorruptImageError(
            f"El archivo '{os.path.basename(image_path)}' es demasiado pequeño ({file_sz} bytes) "
            f"para contener una tabla de particiones válida (mínimo 512 bytes)."
        )
        
    info.details["file_size_gb"] = round(file_sz / (1024**3), 2)
    
    with open(image_path, "rb") as f:
        # 1. Leer Sector 0 (MBR / Protective MBR)
        f.seek(0)
        sector0 = f.read(512)
        if len(sector0) < 512:
            raise CorruptImageError(f"No se pudieron leer los 512 bytes iniciales de '{image_path}'.")
            
        # 2. Leer Sector 1 (GPT Header Check si existe)
        sector1 = b""
        if file_sz >= 1024:
            f.seek(512)
            sector1 = f.read(512)
        
        if len(sector1) == 512 and sector1[:8] == b"EFI PART":
            # --- ARQUITECTURA ROCKCHIP (GPT) ---
            info.partition_scheme = "GPT"
            info.soc_family = "Rockchip"
            info.board_name = "Segam M8 / TV_GAME (Rockchip RK3032/RK3036)"
            
            try:
                part_lba = struct.unpack("<Q", sector1[72:80])[0]
                num_parts = struct.unpack("<I", sector1[80:84])[0]
                entry_sz = struct.unpack("<I", sector1[84:88])[0]
            except struct.error as e:
                raise CorruptImageError(f"Cabecera GPT dañada en '{image_path}': {e}")
                
            # Validaciones de cordura GPT
            if entry_sz < 128 or num_parts == 0 or num_parts > 256:
                raise CorruptImageError(
                    f"Estructura GPT corrupta: {num_parts} particiones con tamaño de entrada {entry_sz} bytes."
                )
                
            table_byte_offset = part_lba * 512
            table_total_bytes = num_parts * entry_sz
            if table_byte_offset + table_total_bytes > file_sz:
                raise CorruptImageError(
                    f"La tabla de particiones GPT apunta más allá del final del archivo ({file_sz} bytes)."
                )
                
            f.seek(table_byte_offset)
            entries_raw = f.read(table_total_bytes)
            if len(entries_raw) < table_total_bytes:
                raise CorruptImageError("Lectura incompleta de la tabla de particiones GPT.")
            
            partitions = []
            for i in range(num_parts):
                e = entries_raw[i*entry_sz : (i+1)*entry_sz]
                t_guid = uuid.UUID(bytes_le=e[:16])
                if t_guid == uuid.UUID(int=0):
                    continue
                try:
                    start_lba = struct.unpack("<Q", e[32:40])[0]
                    end_lba = struct.unpack("<Q", e[40:48])[0]
                    name = e[56:128].decode("utf-16le", errors="ignore").split("\x00")[0]
                    partitions.append((name, start_lba, end_lba))
                except Exception:
                    continue
                
            info.details["partitions"] = partitions
            
            # Partición suele ser 'userdata', 'data' o 'games'
            userdata_part = [p for p in partitions if p[0].lower() in ["userdata", "data", "games"]]
            if userdata_part:
                info.userdata_start_lba = userdata_part[0][1]
            elif partitions:
                info.userdata_start_lba = partitions[-1][1]
            else:
                raise CorruptImageError("No se encontraron particiones válidas en la tabla GPT.")
                
            info.boot_protection_sectors = info.userdata_start_lba
            
            # Validar que userdata esté dentro del archivo
            if info.userdata_start_lba * 512 >= file_sz:
                raise CorruptImageError(
                    f"La partición de usuario GPT (LBA {info.userdata_start_lba}) supera el tamaño del archivo."
                )
            
            # Detectar FS en userdata
            f.seek(info.userdata_start_lba * 512)
            part_bs = f.read(512)
            if part_bs[3:11] == b"EXFAT   ":
                info.userdata_fs_type = "exFAT"
            elif b"FAT32" in part_bs[82:90]:
                info.userdata_fs_type = "FAT32"
            else:
                info.userdata_fs_type = "exFAT"
                
            info.database_type = "sqlite_db"
            
        else:
            # --- ARQUITECTURA ALLWINNER O CLÁSICA (MBR) ---
            # Validación estricta de firma MBR
            if sector0[510:512] != b"\x55\xAA":
                raise CorruptImageError(
                    f"El archivo '{os.path.basename(image_path)}' no posee una firma válida de disco "
                    f"(se esperaba 0x55AA al final del Sector 0 o cabecera 'EFI PART' en Sector 1)."
                )
                
            info.partition_scheme = "MBR"
            p1 = sector0[0x1BE:0x1CE]
            p1_type = p1[4]
            try:
                p1_lba = struct.unpack("<I", p1[8:12])[0]
                p1_sectors = struct.unpack("<I", p1[12:16])[0]
            except struct.error as e:
                raise CorruptImageError(f"Error al decodificar la entrada MBR: {e}")
                
            if p1_lba == 0 and p1_sectors == 0:
                raise CorruptImageError("La tabla MBR no define ninguna partición activa.")
                
            if p1_lba * 512 >= file_sz:
                raise CorruptImageError(
                    f"La partición 1 apunta al LBA {p1_lba} ({p1_lba * 512} bytes), "
                    f"el cual excede el tamaño total del archivo ({file_sz} bytes)."
                )
            
            info.userdata_start_lba = p1_lba
            info.boot_protection_sectors = p1_lba
            
            # Leer boot sector de Partición 1
            f.seek(p1_lba * 512)
            part_bs = f.read(512)
            if b"FAT32" in part_bs[82:90] or p1_type in [0x0B, 0x0C]:
                info.userdata_fs_type = "FAT32"
            elif part_bs[3:11] == b"EXFAT   " or p1_type == 0x07:
                info.userdata_fs_type = "exFAT"
            else:
                info.userdata_fs_type = "FAT32"
                
            # Verificar si es Allwinner M8 o Amlogic
            spl_check = b""
            if file_sz >= (17 * 512):
                f.seek(16 * 512)
                spl_check = f.read(512)
                
            if b"eGON" in spl_check:
                info.soc_family = "Allwinner Sunxi"
                info.board_name = "GameStick Lite M8 v37/v40/v2.3 (Allwinner)"
            else:
                f.seek(0)
                boot_head = f.read(min(p1_lba * 512, 1048576))
                if any(sig in boot_head for sig in [b"8726", b"AMLC", b"AML-LOG", b"uboot"]):
                    info.soc_family = "Amlogic"
                    info.board_name = "GameStick Red Plate (Amlogic AML8726-MXL)"
                else:
                    info.soc_family = "Allwinner (Sunxi / M8 Compatible)"
                    info.board_name = "GameStick Lite M8 (MBR Family)"
                
            info.database_type = "playlist_pl"
            info.details["p1_start_lba"] = p1_lba
            info.details["p1_sectors"] = p1_sectors
            
    return info

if __name__ == "__main__":
    import sys
    test_file = sys.argv[1] if len(sys.argv) > 1 else None
    if test_file and os.path.exists(test_file):
        bi = detect_board(test_file)
        print(f"Placa: {bi.board_name}")
        print(f"Esquema: {bi.partition_scheme}, FS: {bi.userdata_fs_type}")
        print(f"Offset Userdata: Sector {bi.userdata_start_lba}")
        print(f"Base de datos: {bi.database_type}")
