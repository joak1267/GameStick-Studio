"""
GameStick Studio - Universal Optimization Engine
Ejecucion 100% silenciosa en segundo plano (cero ventanas de terminal / cmd emergentes),
captura de telemetria en tiempo real (MB/s, ETA, Porcentaje, GB) y compatibilidad total
para placas Allwinner MBR y Rockchip GPT.
"""
import os, sys, time, struct, math, shutil, zlib, sqlite3, subprocess, re
from core.detector import detect_board
from core.errors import InsufficientCapacityError, ToolExecutionError, CorruptImageError

class OptimizeOptions:
    def __init__(self, input_image, output_image=None, target_mode="32gb", progress_cb=None, log_cb=None, cancel_event=None):
        self.input_image = input_image
        self.target_mode = target_mode # "32gb", "16gb", "lite", "full"
        self.output_image = output_image
        # progress_cb(phase, phase_name, global_pct, status_str, speed_mb, eta_s, phase_cur_b, phase_tot_b, global_cur_b, global_tot_b)
        self.progress_cb = progress_cb
        self.log_cb = log_cb
        self.cancel_event = cancel_event

def _emit_progress(cb, phase, phase_name, global_pct, status_str, speed_mb, eta_s, phase_cur_b, phase_tot_b, global_cur_b, global_tot_b):
    if not cb:
        return
    try:
        cb(phase, phase_name, global_pct, status_str, speed_mb, eta_s, phase_cur_b, phase_tot_b, global_cur_b, global_tot_b)
    except TypeError:
        cb(global_pct, f"[{phase_name}] {status_str}", speed_mb, eta_s, global_cur_b, global_tot_b)

def run_optimization(options):
    cancel_event = options.cancel_event
    log = options.log_cb or (lambda msg, lvl="INFO": None)
    
    if cancel_event and cancel_event.is_set():
        raise InterruptedError("Operación cancelada antes de iniciar.")
        
    board = detect_board(options.input_image)
    log(f"Imagen detectada: {board.board_name} ({board.partition_scheme})")
    
    _emit_progress(options.progress_cb, 1, "Iniciando", 1.0, f"Analizando: {board.board_name}", 0, 0, 0, 1, 0, 1)
        
    in_dir = os.path.dirname(os.path.abspath(options.input_image))
    in_stem = os.path.splitext(os.path.basename(options.input_image))[0]
    
    if not options.output_image:
        options.output_image = os.path.join(in_dir, f"{in_stem}-{options.target_mode}-optimizada.img")
        
    fast_temp = r"C:\Temp"
    try:
        usage = shutil.disk_usage(fast_temp)
        if usage.free > 35 * (1024**3):
            work_dir = os.path.join(fast_temp, f"gs_work_{int(time.time())}")
            os.makedirs(work_dir, exist_ok=True)
        else:
            raise OSError("Espacio insuficiente en C:")
    except Exception:
        temp_candidate = os.path.join(in_dir, f"_gs_temp_{int(time.time())}")
        os.makedirs(temp_candidate, exist_ok=True)
        work_dir = temp_candidate
    
    # Validar que el directorio de trabajo sea escribible
    try:
        test_file = os.path.join(work_dir, ".test_write")
        with open(test_file, "w") as tf:
            tf.write("ok")
        os.remove(test_file)
    except Exception as e:
        raise ToolExecutionError(f"No se puede escribir en el directorio temporal '{work_dir}': {e}")
    
    try:
        if board.partition_scheme == "GPT":
            _optimize_rockchip_gpt(options.input_image, options.output_image, work_dir, options.target_mode, options.progress_cb, log, cancel_event, board)
        else:
            _optimize_allwinner_mbr(options.input_image, options.output_image, work_dir, options.target_mode, options.progress_cb, log, cancel_event)

        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Operación cancelada por el usuario.")

        sz = os.path.getsize(options.output_image)
        log(f"¡Optimización completada con éxito! Tamaño final: {sz/(1024**3):.2f} GB")
        _emit_progress(options.progress_cb, 2, "Completado", 100.0, "Optimización completada con éxito", 0, 0, sz, sz, sz*2, sz*2)
            
        return options.output_image
        
    except InterruptedError:
        log("Operación cancelada por el usuario. Limpiando archivos temporales...", "WARN")
        if os.path.exists(options.output_image):
            try: os.remove(options.output_image)
            except: pass
        raise
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

def _parse_7z_archive_files(seven_zip, src_img):
    """
    Inspecciona en menos de 1 segundo la tabla interna del archivo .img
    para obtener la lista exacta de archivos, carpetas y tamaños.
    """
    creation_flags = 0x08000000  # CREATE_NO_WINDOW
    out = subprocess.check_output(
        [seven_zip, "l", src_img],
        stderr=subprocess.STDOUT,
        creationflags=creation_flags
    ).decode("latin1", "ignore")

    lines = out.splitlines()
    in_files = False
    real_files = []
    for l in lines:
        if l.startswith("-------------------"):
            if not in_files:
                in_files = True
                continue
            else:
                break
        if in_files and len(l) > 53:
            attr = l[20:25].strip()
            size_s = l[26:38].strip()
            name = l[53:].strip()
            if "D" not in attr and size_s.isdigit():
                real_files.append((name, int(size_s)))
    return real_files

def _select_files_for_target_mode(real_files, target_mode):
    """
    Selecciona de forma inteligente los archivos a extraer según el espacio disponible,
    eliminando basura (Spotlight, trashes, system volume) y garantizando que quepan
    en el perfil seleccionado (32GB, 16GB, full, lite).
    """
    garbage_terms = [
        ".spotlight", ".fseventsd", ".trashes", "system volume information",
        "thumbs.db", "desktop.ini", "nosleephd.txt", "screenshots", "states"
    ]
    
    mode_quotas_mb = {
        "lite": 900,
        "16gb": 13800,
        "32gb": 27800,
        "full": 59000
    }
    max_quota_bytes = mode_quotas_mb.get(target_mode, 27800) * 1024 * 1024
    
    selected = []
    cur_bytes = 0
    
    # 1. Archivos del Sistema / Firmware / Boot (100% preservados)
    for name, sz in real_files:
        norm = name.replace("/", "\\")
        n_low = norm.lower()
        if any(g in n_low for g in garbage_terms):
            continue
        if not n_low.startswith(("roms\\", "games\\")):
            selected.append((name, sz))
            cur_bytes += sz
            
    # 2. Carátulas, Boxart y Recursos visuales de la interfaz
    for name, sz in real_files:
        norm = name.replace("/", "\\")
        n_low = norm.lower()
        if any(g in n_low for g in garbage_terms):
            continue
        if n_low.startswith(("roms\\img\\", "roms\\res\\", "games\\img\\", "games\\res\\")) or "cover" in n_low:
            selected.append((name, sz))
            cur_bytes += sz
            
    # 3. Consolas Retro Clásicas (Atari, GB, GBC, MD, NES, SFC, Arcade/MAME/CPS, NeoGeo, etc.)
    core_prefixes = [
        "roms\\atari\\", "roms\\gb\\", "roms\\gbc\\", "roms\\md\\",
        "roms\\nes\\", "roms\\fc\\", "roms\\sfc\\", "roms\\mame\\", "roms\\cps\\",
        "roms\\neogeo\\", "roms\\fba\\", "roms\\arcade\\", "roms\\sega\\", "roms\\sms\\",
        "roms\\gg\\", "roms\\pce\\", "games\\mame\\", "games\\fc\\", "games\\sfc\\"
    ]
    for name, sz in real_files:
        norm = name.replace("/", "\\")
        n_low = norm.lower()
        if any(g in n_low for g in garbage_terms):
            continue
        if any(n_low.startswith(p) for p in core_prefixes):
            if target_mode == "16gb":
                if cur_bytes + sz <= max_quota_bytes:
                    selected.append((name, sz))
                    cur_bytes += sz
            else:
                selected.append((name, sz))
                cur_bytes += sz
                
    # 4. Selección Curada de Clásicos PS1
    ps1_curated_stems = [
        "pepsiman", "tekken", "crash", "mortal kombat", "mk4", "silent hill",
        "resident evil", "biohazard", "dino crisis", "street fighter", "tarzan",
        "castlevania", "gran turismo", "pacman", "alundra", "tony hawk", "wipeout",
        "driver", "medal of honor", "spyro", "tomb raider", "twisted metal"
    ]
    if target_mode in ["32gb", "full"]:
        for name, sz in real_files:
            norm = name.replace("/", "\\")
            n_low = norm.lower()
            if n_low.startswith(("roms\\ps1\\", "games\\ps1\\")):
                stem = os.path.splitext(os.path.basename(norm))[0].lower()
                is_curated = any(cs in stem for cs in ps1_curated_stems)
                if target_mode == "full" or is_curated:
                    if cur_bytes + sz <= max_quota_bytes:
                        selected.append((name, sz))
                        cur_bytes += sz

    # 5. Roms de GBA y otras consolas restantes según cuota disponible
    if target_mode in ["32gb", "full"]:
        selected_set = {n for n, _ in selected}
        for name, sz in real_files:
            if name in selected_set:
                continue
            norm = name.replace("/", "\\")
            n_low = norm.lower()
            if any(g in n_low for g in garbage_terms):
                continue
            if n_low.startswith(("roms\\", "games\\")) and not n_low.startswith(("roms\\ps1\\", "games\\ps1\\")):
                if cur_bytes + sz <= max_quota_bytes:
                    selected.append((name, sz))
                    cur_bytes += sz

    return selected, cur_bytes

def _optimize_allwinner_mbr(src_img, dst_img, work_dir, target_mode, progress_cb=None, log_cb=None, cancel_event=None):
    log = log_cb or (lambda m, l="INFO": None)
    seven_zip = r"C:\Program Files\7-Zip\7z.exe" if os.path.exists(r"C:\Program Files\7-Zip\7z.exe") else "7z"
    creation_flags = 0x08000000  # CREATE_NO_WINDOW
    
    if cancel_event and cancel_event.is_set():
        raise InterruptedError("Operación cancelada.")
        
    # 1. Analizar catálogo en vivo
    log("Analizando tabla de archivos interna de la imagen...")
    _emit_progress(progress_cb, 1, "Análisis de Catálogo", 2.0, "Analizando catálogo del backup...", 0, 0, 0, 1, 0, 1)
        
    real_files = _parse_7z_archive_files(seven_zip, src_img)
    selected_files, total_expected_bytes = _select_files_for_target_mode(real_files, target_mode)
    
    log(f"Catálogo clasificado: {len(selected_files):,} archivos seleccionados ({total_expected_bytes/(1024**3):.2f} GB).")
    
    # Trabajo total global: Fase 1 (extraer X bytes) + Fase 2 (escribir X bytes)
    global_tot_bytes = total_expected_bytes * 2
    
    _emit_progress(progress_cb, 1, "Extracción de Juegos", 5.0, f"Catálogo listo: {len(selected_files):,} archivos", 0, 0, 0, total_expected_bytes, 0, global_tot_bytes)
        
    # 2. Generar archivo de lista de extracción para 7-Zip
    extract_list_path = os.path.join(work_dir, "extract_list.txt")
    with open(extract_list_path, "w", encoding="utf-8") as f:
        for name, _ in selected_files:
            f.write(name.replace("/", "\\") + "\n")
            
    # 3. Extraer en 1 SOLO PASE con monitoreo de telemetría en tiempo real
    cmd = [seven_zip, "x", src_img, f"-o{work_dir}", "-y", f"@{extract_list_path}"]
    p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=creation_flags)
    
    log("Fase 1/2 iniciada: Extrayendo catálogo de juegos y firmware limpio...")
    t0 = time.time()
    last_update = 0
    speed_mb = 0.0
    cur_bytes = 0
    
    while p.poll() is None:
        if cancel_event and cancel_event.is_set():
            p.kill()
            p.wait()
            raise InterruptedError("Operación cancelada por el usuario.")
            
        time.sleep(0.18)
        now = time.time()
        if now - last_update >= 0.25:
            cur_bytes = 0
            latest_file = ""
            latest_mtime = 0
            
            for root, dirs, files in os.walk(work_dir):
                for fn in files:
                    if fn == "extract_list.txt":
                        continue
                    fp = os.path.join(root, fn)
                    try:
                        st = os.stat(fp)
                        cur_bytes += st.st_size
                        if st.st_mtime >= latest_mtime:
                            latest_mtime = st.st_mtime
                            latest_file = fn
                    except:
                        pass
                        
            elapsed = max(0.05, now - t0)
            inst_speed = (cur_bytes / (1024 * 1024)) / elapsed
            if speed_mb == 0.0:
                speed_mb = inst_speed
            else:
                speed_mb = 0.65 * speed_mb + 0.35 * inst_speed
                
            # Fase 1 cubre de 0% a 50% global
            global_cur_b = cur_bytes
            rem_global_b = max(0, global_tot_bytes - global_cur_b)
            eta_s = rem_global_b / (speed_mb * 1024 * 1024) if speed_mb > 0 else 0
            global_pct = 5.0 + min(45.0, (cur_bytes / max(1, total_expected_bytes)) * 45.0)
            
            status_msg = f"Extrayendo: {latest_file}" if latest_file else "Extrayendo catálogo de juegos..."
            if len(status_msg) > 38:
                status_msg = status_msg[:35] + "..."
                
            _emit_progress(progress_cb, 1, "Extracción de Juegos", global_pct, status_msg, speed_mb, eta_s, cur_bytes, total_expected_bytes, global_cur_b, global_tot_bytes)
            last_update = now
            
    p.wait()
    if cancel_event and cancel_event.is_set():
        raise InterruptedError("Operación cancelada por el usuario.")
        
    if p.returncode is not None and p.returncode > 1:
        raise ToolExecutionError(
            f"7-Zip finalizó con código de error fatal {p.returncode}. "
            f"Verifique que la imagen de origen no esté dañada y que haya suficiente espacio libre en el disco."
        )
        
    log("Fase 1/2 completada: Extracción de juegos y firmware finalizada con éxito.")
    
    # 4. Limpieza de archivos temporales y sincronización de playlists
    _emit_progress(progress_cb, 1, "Sincronizando Playlists", 50.0, "Sincronizando playlists y eliminando temporales...", 0, 0, total_expected_bytes, total_expected_bytes, total_expected_bytes, global_tot_bytes)
        
    for root, dirs, files in os.walk(work_dir, topdown=False):
        for f in files:
            if f.lower() in ["nosleephd.txt", "desktop.ini", "thumbs.db"]:
                try: os.remove(os.path.join(root, f))
                except: pass
        for d in dirs:
            if d.lower() in ["system volume information", "screenshots", "states", ".spotlight-v100", ".fseventsd"]:
                shutil.rmtree(os.path.join(root, d), ignore_errors=True)

    pl_dir = os.path.join(work_dir, "playlist")
    if os.path.exists(pl_dir):
        for pl_f in os.listdir(pl_dir):
            if not pl_f.endswith(".pl"):
                continue
            pl_path = os.path.join(pl_dir, pl_f)
            sys_name = pl_f[:-3]
            roms_sys = os.path.join(work_dir, "roms", sys_name)
            if pl_f in ["favorite.pl", "history.pl"]:
                with open(pl_path, "wb") as fh:
                    fh.write(b"0\n")
                continue
            if os.path.exists(roms_sys):
                present = set(os.listdir(roms_sys))
                with open(pl_path, "r", encoding="utf-8", errors="ignore") as fh:
                    lines = fh.readlines()
                matched = [l for l in lines if l.split(" <")[0].strip() in present]
                with open(pl_path, "w", encoding="utf-8") as fh:
                    fh.writelines(matched)
                    
    # 5. Sintetizar imagen FAT32 MBR con bootloader exacto y batch buffering de 32MB
    log("Fase 2/2 iniciada: Sintetizando imagen MBR con Batch Buffering acelerado...")
    _synthesize_allwinner_mbr_image(src_img, dst_img, work_dir, target_mode, progress_cb, log, cancel_event, total_expected_bytes, global_tot_bytes)

def _synthesize_allwinner_mbr_image(src_img, dst_img, work_dir, target_mode, progress_cb=None, log_cb=None, cancel_event=None, phase1_bytes=0, global_tot_bytes=0):
    log = log_cb or (lambda m, l="INFO": None)
    mode_mb_map = {"lite": 1024, "16gb": 14900, "32gb": 29500, "full": 59500}
    TOTAL_MB = mode_mb_map.get(target_mode, 29500)
    sector_size = 512
    total_sectors = (TOTAL_MB * 1024 * 1024) // sector_size

    # Inspección dinámica de la imagen original (compatible con Allwinner, Amlogic, etc.)
    with open(src_img, "rb") as f_src_info:
        f_src_info.seek(0x1BE)
        orig_p1 = f_src_info.read(16)
        p1_status = orig_p1[0]
        p1_chs_start = orig_p1[1:4]
        p1_type = orig_p1[4]
        p1_chs_end = orig_p1[5:8]
        p1_start_sector = struct.unpack("<I", orig_p1[8:12])[0]
        if p1_start_sector == 0:
            p1_start_sector = 2048

        f_src_info.seek(p1_start_sector * sector_size)
        orig_vbr = f_src_info.read(512)
        orig_oem = orig_vbr[3:11] if orig_vbr[3:11].strip() else b"MSDOS5.0"
        orig_spc = orig_vbr[13] if orig_vbr[13] in (32, 64) else 64
        orig_res_sec = struct.unpack("<H", orig_vbr[14:16])[0] if orig_vbr[14:16] != b"\x00\x00" else 32
        orig_fats = orig_vbr[16] if orig_vbr[16] in (1, 2) else 2
        orig_vol_id = struct.unpack("<I", orig_vbr[67:71])[0] if orig_vbr[66] == 0x29 else 0x24210FBF
        orig_vol_lbl = orig_vbr[71:82] if orig_vbr[66] == 0x29 else b"           "

    part_start_sector = p1_start_sector
    part_sectors = total_sectors - part_start_sector
    sec_per_clus = orig_spc
    cluster_bytes = sec_per_clus * sector_size
    reserved_sectors = orig_res_sec
    num_fats = orig_fats

    temp_clusters = (part_sectors - reserved_sectors) // sec_per_clus
    fat_size_sectors = math.ceil(((temp_clusters + 2) * 4) / sector_size)
    data_start_sector = reserved_sectors + (num_fats * fat_size_sectors)
    data_sectors = part_sectors - data_start_sector
    total_clusters = data_sectors // sec_per_clus
    fat_size_sectors = math.ceil(((total_clusters + 2) * 4) / sector_size)
    data_start_sector = reserved_sectors + (num_fats * fat_size_sectors)
    data_sectors = part_sectors - data_start_sector
    total_clusters = data_sectors // sec_per_clus

    fat_entries = [0] * (total_clusters + 2)
    fat_entries[0] = 0x0FFFFFF8
    fat_entries[1] = 0x0FFFFFFF
    fat_entries[2] = 0x0FFFFFFF

    allocated_clusters = 3
    dir_clusters_data = {2: bytearray(cluster_bytes)}

    def allocate_dir_clus():
        nonlocal allocated_clusters
        if allocated_clusters >= len(fat_entries):
            raise InsufficientCapacityError("Se agotó el espacio de clústeres al asignar directorios en la tabla FAT32.")
        c = allocated_clusters
        allocated_clusters += 1
        fat_entries[c] = 0x0FFFFFFF
        dir_clusters_data[c] = bytearray(cluster_bytes)
        return c

    def allocate_file_clusters(count):
        nonlocal allocated_clusters
        if allocated_clusters + count > len(fat_entries):
            raise InsufficientCapacityError(
                f"Se agotó el espacio de clústeres al intentar asignar {count} clústeres en la tabla FAT32."
            )
        first = allocated_clusters
        for i in range(count):
            c = first + i
            fat_entries[c] = 0x0FFFFFFF if i == count - 1 else c + 1
        allocated_clusters += count
        return first

    def make_lfn(long_name, short_name, chksum):
        name_chars = list(long_name)
        chunks = [name_chars[i:i+13] for i in range(0, len(name_chars), 13)]
        entries = []
        for seq, chunk in enumerate(chunks, 1):
            is_last = (seq == len(chunks))
            seq_byte = seq | (0x40 if is_last else 0x00)
            ucs = [ord(c) for c in chunk]
            if len(ucs) < 13:
                ucs.append(0x0000)
                while len(ucs) < 13:
                    ucs.append(0xFFFF)
            p1 = struct.pack("<5H", *ucs[0:5])
            p2 = struct.pack("<6H", *ucs[5:11])
            p3 = struct.pack("<2H", *ucs[11:13])
            ent = bytearray(32)
            ent[0] = seq_byte
            ent[1:11] = p1
            ent[11] = 0x0F
            ent[13] = chksum
            ent[14:26] = p2
            ent[28:32] = p3
            entries.append(ent)
        entries.reverse()
        return entries

    def short_chksum(sb):
        chk = 0
        for b in sb:
            chk = (((chk & 1) << 7) + (chk >> 1) + b) & 0xFF
        return chk

    def make_short(long_name, is_dir, existing):
        clean = "".join(c.upper() for c in long_name if c.isalnum() or c in "_-") or "FILE"
        if "." in long_name and not is_dir:
            base, ext = long_name.rsplit(".", 1)
            base_c = "".join(c.upper() for c in base if c.isalnum() or c in "_-")
            ext_c = "".join(c.upper() for c in ext if c.isalnum() or c in "_-")[:3]
        else:
            base_c = clean
            ext_c = ""
        base_c = base_c[:8]
        counter = 1
        while True:
            if counter == 1 and len(base_c) <= 8 and (base_c + ("." + ext_c if ext_c else "")).upper() == long_name.upper():
                cand = (base_c.ljust(8)[:8] + ext_c.ljust(3)[:3]).encode("ascii", "replace")
                if cand not in existing:
                    return cand
            suf = f"~{counter}"
            cand = ((base_c[:8-len(suf)] + suf).ljust(8)[:8] + ext_c.ljust(3)[:3]).encode("ascii", "replace")
            if cand not in existing:
                return cand
            counter += 1

    def add_ent(parent_c, name, is_dir=False, start_c=0, sz=0):
        existing = set()
        chain = []
        c = parent_c
        while c < 0x0FFFFFF8:
            chain.append(c)
            c = fat_entries[c]
        for cl in chain:
            d = dir_clusters_data[cl]
            for off in range(0, len(d), 32):
                if d[off] == 0:
                    break
                if d[off] != 0xE5 and d[off+11] != 0x0F:
                    existing.add(bytes(d[off:off+11]))
        short_b = make_short(name, is_dir, existing)
        chk = short_chksum(short_b)
        needs_lfn = (short_b.decode('latin1', 'ignore').strip() != name.upper()) or (len(name) > 12)
        lfns = make_lfn(name, short_b, chk) if needs_lfn else []
        main_e = bytearray(32)
        main_e[0:11] = short_b
        main_e[11] = 0x10 if is_dir else 0x20
        dt_t, dt_d = 0x6000, 0x54D5
        struct.pack_into("<HHH", main_e, 14, dt_t, dt_d, dt_d)
        struct.pack_into("<H", main_e, 20, (start_c >> 16) & 0xFFFF)
        struct.pack_into("<HH", main_e, 22, dt_t, dt_d)
        struct.pack_into("<HI", main_e, 26, start_c & 0xFFFF, sz)
        all_e = lfns + [main_e]
        needed = len(all_e)
        placed = False
        for cl in chain:
            d = dir_clusters_data[cl]
            free_cnt, start_off = 0, 0
            for off in range(0, len(d), 32):
                if d[off] in (0, 0xE5):
                    if free_cnt == 0:
                        start_off = off
                    free_cnt += 1
                    if free_cnt == needed:
                        for i, e in enumerate(all_e):
                            d[start_off + i*32 : start_off + (i+1)*32] = e
                        placed = True
                        break
                else:
                    free_cnt = 0
            if placed:
                break
        if not placed:
            new_c = allocate_dir_clus()
            fat_entries[chain[-1]] = new_c
            fat_entries[new_c] = 0x0FFFFFFF
            d = dir_clusters_data[new_c]
            for i, e in enumerate(all_e):
                d[i*32 : (i+1)*32] = e

    def mkdir_c(parent_c, name):
        nc = allocate_dir_clus()
        d = dir_clusters_data[nc]
        dt_t, dt_d = 0x6000, 0x54D5
        dot = bytearray(32); dot[0:11] = b".          "; dot[11] = 0x10
        struct.pack_into("<HHH", dot, 14, dt_t, dt_d, dt_d)
        struct.pack_into("<H", dot, 20, (nc >> 16) & 0xFFFF)
        struct.pack_into("<HH", dot, 22, dt_t, dt_d)
        struct.pack_into("<HI", dot, 26, nc & 0xFFFF, 0)
        d[0:32] = dot
        dotdot = bytearray(32); dotdot[0:11] = b"..         "; dotdot[11] = 0x10
        pe = parent_c if parent_c != 2 else 0
        struct.pack_into("<HHH", dotdot, 14, dt_t, dt_d, dt_d)
        struct.pack_into("<H", dotdot, 20, (pe >> 16) & 0xFFFF)
        struct.pack_into("<HH", dotdot, 22, dt_t, dt_d)
        struct.pack_into("<HI", dotdot, 26, pe & 0xFFFF, 0)
        d[32:64] = dotdot
        add_ent(parent_c, name, is_dir=True, start_c=nc, sz=0)
        return nc

    file_allocations = []
    def register_file(parent_c, name, local_path):
        sz = os.path.getsize(local_path)
        if sz == 0:
            sc = 0
        else:
            num_c = math.ceil(sz / cluster_bytes)
            sc = allocate_file_clusters(num_c)
        add_ent(parent_c, name, is_dir=False, start_c=sc, sz=sz)
        if sz > 0:
            file_allocations.append((sc, local_path, sz))

    def scan_dir(parent_c, local_path):
        for item in sorted(os.listdir(local_path)):
            ip = os.path.join(local_path, item)
            if os.path.isdir(ip):
                nc = mkdir_c(parent_c, item)
                scan_dir(nc, ip)
            else:
                register_file(parent_c, item, ip)

    # Pre-cálculo de capacidad requerida antes de la asignación
    total_raw_sz = 0
    estimated_clusters = 3
    for root, _, files in os.walk(work_dir):
        for f in files:
            if f == "extract_list.txt":
                continue
            try:
                fsz = os.path.getsize(os.path.join(root, f))
                total_raw_sz += fsz
                estimated_clusters += math.ceil(fsz / cluster_bytes) if fsz > 0 else 0
            except:
                pass

    estimated_clusters = int(estimated_clusters * 1.05) + 100
    if estimated_clusters > total_clusters:
        raise InsufficientCapacityError(
            f"El catálogo de archivos a sintetizar ({round(total_raw_sz / (1024**3), 2)} GB, ~{estimated_clusters} clústeres) "
            f"supera la capacidad máxima de la partición ({round((total_clusters * cluster_bytes) / (1024**3), 2)} GB, {total_clusters} clústeres) "
            f"para el modo '{target_mode}'. Seleccione un modo con mayor capacidad o reduzca las ROMs seleccionadas."
        )

    for fname in sorted(os.listdir(work_dir)):
        fp = os.path.join(work_dir, fname)
        if os.path.isdir(fp):
            nc = mkdir_c(2, fname)
            scan_dir(nc, fp)
        else:
            register_file(2, fname, fp)

    file_allocations.sort(key=lambda x: x[0])
    file_map = {sc: (path, sz) for sc, path, sz in file_allocations}
    total_data_bytes = sum(sz for _, _, sz in file_allocations)
    bytes_copied = 0
    t0_write = time.time()
    last_cb = 0
    
    # BATCH BUFFERING DE 32 MB PARA ACELERAR ESCRITURA EN DISCOS MECÁNICOS (HDD)
    BATCH_SIZE = 32 * 1024 * 1024
    write_buf = bytearray()

    with open(dst_img, "wb") as f_out, open(src_img, "rb") as f_src:
        # 1. Leer y preservar el bootloader exacto de fábrica (sectores 0 a part_start_sector - 1)
        f_src.seek(0)
        bootloader_data = bytearray(f_src.read(part_start_sector * sector_size))
        
        # Actualizar particion 1 en MBR (offset 0x1BE en sector 0)
        p1 = bytearray(16)
        p1[0] = p1_status if p1_status != 0 else 0x80  # Preservar flag booteable (0x80)
        p1[1:4] = p1_chs_start
        p1[4] = p1_type if p1_type != 0 else 0x0C      # FAT32 LBA
        p1[5:8] = p1_chs_end
        struct.pack_into("<II", p1, 8, part_start_sector, part_sectors)
        bootloader_data[0x1BE:0x1CE] = p1
        bootloader_data[510:512] = b"\x55\xAA"
        
        f_out.write(bootloader_data)
        
        # 2. VBR, FSInfo y tablas FAT
        vbr = bytearray(512)
        vbr[0:3] = b"\xEB\x58\x90"; vbr[3:11] = orig_oem
        struct.pack_into("<HBHBHHBHHHII", vbr, 11,
            sector_size, sec_per_clus, reserved_sectors, num_fats, 0, 0, 0xF8, 0, 63, 255, part_start_sector, part_sectors
        )
        struct.pack_into("<IHHIHH", vbr, 36, fat_size_sectors, 0, 0, 2, 1, 6)
        vbr[64] = 0x80; vbr[66] = 0x29
        struct.pack_into("<I", vbr, 67, orig_vol_id)
        vbr[71:82] = orig_vol_lbl
        vbr[82:90] = b"FAT32   "
        vbr[510:512] = b"\x55\xAA"
        
        fsi = bytearray(512)
        struct.pack_into("<I", fsi, 0, 0x41615252)
        struct.pack_into("<I", fsi, 484, 0x61417272)
        free_c = total_clusters - (allocated_clusters - 2)
        struct.pack_into("<II", fsi, 488, free_c, allocated_clusters)
        struct.pack_into("<I", fsi, 508, 0xAA550000)
        
        reserved_area = bytearray(reserved_sectors * sector_size)
        reserved_area[0:512] = vbr
        reserved_area[512:1024] = fsi
        if reserved_sectors >= 8:
            reserved_area[6*512 : 7*512] = vbr
            reserved_area[7*512 : 8*512] = fsi
        f_out.write(reserved_area)
        
        fat_b = bytearray(fat_size_sectors * 512)
        for i, v in enumerate(fat_entries):
            struct.pack_into("<I", fat_b, i*4, v & 0x0FFFFFFF)
        for _ in range(num_fats):
            f_out.write(fat_b)
        
        # 3. Escribir clusters de datos con Batch Buffering y telemetría continua
        curr_c = 2
        buf_read = 4 * 1024 * 1024
        
        while curr_c < allocated_clusters:
            if cancel_event and cancel_event.is_set():
                raise InterruptedError("Operación cancelada por el usuario.")
                
            if curr_c in dir_clusters_data:
                write_buf.extend(dir_clusters_data[curr_c])
                if len(write_buf) >= BATCH_SIZE:
                    f_out.write(write_buf)
                    write_buf.clear()
                curr_c += 1
            elif curr_c in file_map:
                fpath, fsz = file_map[curr_c]
                fname = os.path.basename(fpath)
                num_c = math.ceil(fsz / cluster_bytes)
                with open(fpath, "rb") as fh:
                    copied = 0
                    while copied < fsz:
                        if cancel_event and cancel_event.is_set():
                            raise InterruptedError("Operación cancelada por el usuario.")
                        chunk = fh.read(min(buf_read, fsz - copied))
                        if not chunk:
                            break
                        write_buf.extend(chunk)
                        if len(write_buf) >= BATCH_SIZE:
                            f_out.write(write_buf)
                            write_buf.clear()
                            
                        copied += len(chunk)
                        bytes_copied += len(chunk)
                        
                        now = time.time()
                        if now - last_cb >= 0.25 or bytes_copied == total_data_bytes:
                            last_cb = now
                            elapsed = max(0.05, now - t0_write)
                            speed_mb = (bytes_copied / (1024*1024)) / elapsed
                            
                            # Telemetría global continua (50% a 99%)
                            global_cur_b = phase1_bytes + bytes_copied
                            rem_global_b = max(0, global_tot_bytes - global_cur_b)
                            eta_s = rem_global_b / (speed_mb * 1024 * 1024) if speed_mb > 0 else 0
                            global_pct = 50.0 + min(48.0, (bytes_copied / max(1, total_data_bytes)) * 48.0)
                            
                            status_msg = f"Sintetizando: {fname}"
                            if len(status_msg) > 38:
                                status_msg = status_msg[:35] + "..."
                                
                            _emit_progress(progress_cb, 2, "Síntesis de Imagen MBR", global_pct, status_msg, speed_mb, eta_s, bytes_copied, total_data_bytes, global_cur_b, global_tot_bytes)
                            
                    cluster_rem = (num_c * cluster_bytes) - fsz
                    if cluster_rem > 0:
                        write_buf.extend(bytearray(cluster_rem))
                        if len(write_buf) >= BATCH_SIZE:
                            f_out.write(write_buf)
                            write_buf.clear()
                curr_c += num_c
            else:
                write_buf.extend(bytearray(cluster_bytes))
                if len(write_buf) >= BATCH_SIZE:
                    f_out.write(write_buf)
                    write_buf.clear()
                curr_c += 1
                
        # Vaciar remanente del buffer de memoria
        if write_buf:
            f_out.write(write_buf)
            write_buf.clear()
                
        rem_bytes = (TOTAL_MB * 1024 * 1024) - f_out.tell()
        if rem_bytes > 0:
            zero_chunk = bytearray(16 * 1024 * 1024)
            while rem_bytes > 0:
                w = min(rem_bytes, len(zero_chunk))
                f_out.write(zero_chunk[:w])
                rem_bytes -= w

# =============================================================================
# MOTOR ROCKCHIP GPT (EXTRACCIÓN NATIVA EXFAT + SÍNTESIS GPT)
# =============================================================================
def _optimize_rockchip_gpt(src_img, dst_img, work_dir, target_mode, progress_cb=None, log_cb=None, cancel_event=None, board=None):
    log = log_cb or (lambda m, l="INFO": None)
    if progress_cb:
        _emit_progress(progress_cb, 1, "Analizando Partición", 5.0, "Analizando partición exFAT Rockchip...", 0, 0, 0, 1, 0, 1)

    part_offset = (board.userdata_start_lba * 512) if (board and board.userdata_start_lba > 0) else 84934656
    
    with open(src_img, "rb") as f:
        f.seek(part_offset)
        bs = f.read(512)
        
        vol_len = struct.unpack("<Q", bs[72:80])[0]
        fat_off = struct.unpack("<I", bs[80:84])[0] * 512
        fat_len = struct.unpack("<I", bs[84:88])[0] * 512
        heap_off = struct.unpack("<I", bs[88:92])[0] * 512
        clus_cnt = struct.unpack("<I", bs[92:96])[0]
        root_clus = struct.unpack("<I", bs[96:100])[0]
        sec_shift = bs[108]
        sec_per_clus_shift = bs[109]
        clus_bytes = (1 << sec_shift) * (1 << sec_per_clus_shift)
        
        f.seek(part_offset + fat_off)
        fat_raw = f.read(fat_len)
        
        def read_fat(c):
            if c * 4 + 4 <= len(fat_raw):
                return struct.unpack_from("<I", fat_raw, c * 4)[0]
            return 0xFFFFFFFF
            
        def clus_to_global(c):
            return part_offset + heap_off + ((c - 2) * clus_bytes)
            
        def get_cluster_chain_bytes(start_c, data_sz, flags):
            data = bytearray()
            if start_c < 2:
                return data
            num_clus = math.ceil(data_sz / clus_bytes) if data_sz > 0 else 1
            if flags & 0x02:
                for i in range(num_clus):
                    c = start_c + i
                    f.seek(clus_to_global(c))
                    data.extend(f.read(clus_bytes))
            else:
                curr_c = start_c
                visited = set()
                while 2 <= curr_c < 0xFFFFFFF7 and curr_c not in visited:
                    visited.add(curr_c)
                    f.seek(clus_to_global(curr_c))
                    data.extend(f.read(clus_bytes))
                    curr_c = read_fat(curr_c)
            return data

        def extract_file(start_c, data_sz, flags, out_path):
            if data_sz == 0:
                with open(out_path, "wb") as out_f:
                    pass
                return
            num_clus = math.ceil(data_sz / clus_bytes)
            with open(out_path, "wb") as out_f:
                copied = 0
                if flags & 0x02:
                    for i in range(num_clus):
                        c = start_c + i
                        f.seek(clus_to_global(c))
                        chunk = f.read(min(clus_bytes, data_sz - copied))
                        out_f.write(chunk)
                        copied += len(chunk)
                        if copied >= data_sz:
                            break
                else:
                    curr_c = start_c
                    visited = set()
                    while 2 <= curr_c < 0xFFFFFFF7 and curr_c not in visited and copied < data_sz:
                        visited.add(curr_c)
                        f.seek(clus_to_global(curr_c))
                        chunk = f.read(min(clus_bytes, data_sz - copied))
                        out_f.write(chunk)
                        copied += len(chunk)
                        curr_c = read_fat(curr_c)

        def read_directory(clus, data_sz=0, flags=0):
            ddata = get_cluster_chain_bytes(clus, data_sz, flags)
            entries = []
            i = 0
            while i + 32 <= len(ddata):
                entry_type = ddata[i]
                if entry_type == 0:
                    break
                if entry_type == 0x85:
                    sec_count = ddata[i+1]
                    attr = struct.unpack("<H", ddata[i+4:i+6])[0]
                    if i + (sec_count + 1) * 32 <= len(ddata):
                        stream_ent = ddata[i+32:i+64]
                        s_flags = stream_ent[1]
                        valid_sz = struct.unpack("<Q", stream_ent[8:16])[0]
                        first_clus = struct.unpack("<I", stream_ent[20:24])[0]
                        s_data_sz = struct.unpack("<Q", stream_ent[24:32])[0]
                        name_parts = []
                        for n_idx in range(2, sec_count + 1):
                            fn_ent = ddata[i + n_idx*32 : i + (n_idx+1)*32]
                            chars = fn_ent[2:32]
                            try:
                                name_parts.append(chars.decode("utf-16le").split("\x00")[0])
                            except:
                                pass
                        full_name = "".join(name_parts)
                        is_dir = bool(attr & 0x10)
                        entries.append((full_name, is_dir, s_data_sz, first_clus, s_flags))
                        i += (sec_count + 1) * 32
                        continue
                i += 32
            return entries

        ps1_curated_stems = [
            "alundra", "castlevania", "crash bandicoot", "crash bash", "dino crisis",
            "driver", "gran turismo", "klonoa", "mortal kombat", "pacman", "pepsiman",
            "rayman", "resident evil", "silent hill", "street fighter", "tarzan",
            "tekken", "tony hawk", "wipeout"
        ]

        visited_clusters = set()
        def extract_dir_recursive(clus, data_sz, flags, target_local_dir, is_ps1=False, depth=0):
            if depth > 32:
                log(f"Advertencia: Profundidad máxima de directorio alcanzada ({depth}) en {target_local_dir}.", "WARN")
                return
            if clus != 0:
                if clus in visited_clusters:
                    log(f"Advertencia: Ciclo detectado en clúster {clus}. Omitiendo para evitar recursión infinita.", "WARN")
                    return
                visited_clusters.add(clus)

            os.makedirs(target_local_dir, exist_ok=True)
            items = read_directory(clus, data_sz, flags)
            for name, is_dir, sz, fc, fl in items:
                if name.lower() in ["system volume information", "nosleephd.txt", "desktop.ini", "thumbs.db", "screenshots", "states"]:
                    continue
                item_local_path = os.path.join(target_local_dir, name)
                if is_dir:
                    extract_dir_recursive(fc, sz, fl, item_local_path, is_ps1=(name.lower() == "ps1"), depth=depth + 1)
                else:
                    if is_ps1:
                        if target_mode == "16gb":
                            continue
                        elif target_mode == "32gb":
                            stem = os.path.splitext(name)[0].lower()
                            if not any(cs in stem for cs in ps1_curated_stems):
                                continue
                    extract_file(fc, sz, fl, item_local_path)

        if progress_cb:
            progress_cb(15, "Extrayendo sistema y catalogo Rockchip nativo...", 0, 0, 0, 0)

        root_items = read_directory(root_clus, 0, 0)
        for name, is_dir, sz, fc, fl in root_items:
            if name.lower() in ["system volume information", "nosleephd.txt"]:
                continue
            local_p = os.path.join(work_dir, name)
            if is_dir:
                extract_dir_recursive(fc, sz, fl, local_p)
            else:
                extract_file(fc, sz, fl, local_p)

    _sync_sqlite_databases(work_dir)
    _synthesize_rockchip_gpt_image(src_img, dst_img, work_dir, target_mode, progress_cb)

def _sync_sqlite_databases(work_dir):
    for db_name in ["games.db", "database.sqlite3"]:
        db_path = os.path.join(work_dir, db_name)
        if not os.path.exists(db_path):
            continue
        try:
            conn = sqlite3.connect(db_path)
            cursor = conn.cursor()
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
            tables = [r[0] for r in cursor.fetchall()]
            
            for t in ["games", "roms", "gamelist"]:
                if t in tables:
                    cursor.execute(f"PRAGMA table_info({t});")
                    cols = [c[1] for c in cursor.fetchall()]
                    path_col = next((c for c in cols if "path" in c.lower() or "file" in c.lower() or "rom" in c.lower()), None)
                    if path_col:
                        cursor.execute(f"SELECT rowid, {path_col} FROM {t};")
                        rows = cursor.fetchall()
                        to_delete = []
                        for rid, fpath in rows:
                            if not fpath:
                                continue
                            norm_path = fpath.replace("/", os.sep).replace("\\", os.sep).lstrip(os.sep)
                            full_f = os.path.join(work_dir, norm_path)
                            if not os.path.exists(full_f):
                                to_delete.append(rid)
                        if to_delete:
                            cursor.executemany(f"DELETE FROM {t} WHERE rowid = ?;", [(rid,) for rid in to_delete])
                            conn.commit()
            conn.close()
        except Exception as e:
            print(f"Aviso en sincronizacion SQLite {db_name}: {e}")

def _synthesize_rockchip_gpt_image(src_img, dst_img, work_dir, target_mode, progress_cb=None):
    mode_mb_map = {"lite": 1024, "16gb": 14900, "32gb": 29500, "full": 59500}
    TOTAL_MB = mode_mb_map.get(target_mode, 29500)
    TOTAL_SECTORS = (TOTAL_MB * 1024 * 1024) // 512
    USERDATA_START_LBA = 165888
    USERDATA_END_LBA = TOTAL_SECTORS - 34
    USERDATA_SECTORS = USERDATA_END_LBA - USERDATA_START_LBA + 1

    CLUSTER_KB = 32
    sector_size = 512
    part_start_sector = USERDATA_START_LBA
    part_sectors = USERDATA_SECTORS
    sec_per_clus = (CLUSTER_KB * 1024) // sector_size
    cluster_bytes = sec_per_clus * sector_size
    reserved_sectors = 32
    num_fats = 2

    temp_clusters = (part_sectors - reserved_sectors) // sec_per_clus
    fat_size_sectors = math.ceil(((temp_clusters + 2) * 4) / sector_size)
    data_start_sector = reserved_sectors + (num_fats * fat_size_sectors)
    data_sectors = part_sectors - data_start_sector
    total_clusters = data_sectors // sec_per_clus
    fat_size_sectors = math.ceil(((total_clusters + 2) * 4) / sector_size)
    data_start_sector = reserved_sectors + (num_fats * fat_size_sectors)
    data_sectors = part_sectors - data_start_sector
    total_clusters = data_sectors // sec_per_clus

    fat_entries = [0] * (total_clusters + 2)
    fat_entries[0] = 0x0FFFFFF8
    fat_entries[1] = 0x0FFFFFFF
    fat_entries[2] = 0x0FFFFFFF

    allocated_clusters = 3
    dir_clusters_data = {2: bytearray(cluster_bytes)}

    def allocate_dir_clus():
        nonlocal allocated_clusters
        if allocated_clusters >= len(fat_entries):
            raise InsufficientCapacityError("Se agotó el espacio de clústeres al asignar directorios en la partición GPT.")
        c = allocated_clusters
        allocated_clusters += 1
        fat_entries[c] = 0x0FFFFFFF
        dir_clusters_data[c] = bytearray(cluster_bytes)
        return c

    def allocate_file_clusters(count):
        nonlocal allocated_clusters
        if allocated_clusters + count > len(fat_entries):
            raise InsufficientCapacityError(
                f"Se agotó el espacio de clústeres al intentar asignar {count} clústeres en la partición GPT."
            )
        first = allocated_clusters
        for i in range(count):
            c = first + i
            fat_entries[c] = 0x0FFFFFFF if i == count - 1 else c + 1
        allocated_clusters += count
        return first

    def make_lfn(long_name, short_name, chksum):
        name_chars = list(long_name)
        chunks = [name_chars[i:i+13] for i in range(0, len(name_chars), 13)]
        entries = []
        for seq, chunk in enumerate(chunks, 1):
            is_last = (seq == len(chunks))
            seq_byte = seq | (0x40 if is_last else 0x00)
            ucs = [ord(c) for c in chunk]
            if len(ucs) < 13:
                ucs.append(0x0000)
                while len(ucs) < 13:
                    ucs.append(0xFFFF)
            p1 = struct.pack("<5H", *ucs[0:5])
            p2 = struct.pack("<6H", *ucs[5:11])
            p3 = struct.pack("<2H", *ucs[11:13])
            ent = bytearray(32)
            ent[0] = seq_byte
            ent[1:11] = p1
            ent[11] = 0x0F
            ent[13] = chksum
            ent[14:26] = p2
            ent[28:32] = p3
            entries.append(ent)
        entries.reverse()
        return entries

    def short_chksum(sb):
        chk = 0
        for b in sb:
            chk = (((chk & 1) << 7) + (chk >> 1) + b) & 0xFF
        return chk

    def make_short(long_name, is_dir, existing):
        clean = "".join(c.upper() for c in long_name if c.isalnum() or c in "_-") or "FILE"
        if "." in long_name and not is_dir:
            base, ext = long_name.rsplit(".", 1)
            base_c = "".join(c.upper() for c in base if c.isalnum() or c in "_-")
            ext_c = "".join(c.upper() for c in ext if c.isalnum() or c in "_-")[:3]
        else:
            base_c = clean
            ext_c = ""
        base_c = base_c[:8]
        counter = 1
        while True:
            if counter == 1 and len(base_c) <= 8 and (base_c + ("." + ext_c if ext_c else "")).upper() == long_name.upper():
                cand = (base_c.ljust(8)[:8] + ext_c.ljust(3)[:3]).encode("ascii", "replace")
                if cand not in existing:
                    return cand
            suf = f"~{counter}"
            cand = ((base_c[:8-len(suf)] + suf).ljust(8)[:8] + ext_c.ljust(3)[:3]).encode("ascii", "replace")
            if cand not in existing:
                return cand
            counter += 1

    def add_ent(parent_c, name, is_dir=False, start_c=0, sz=0):
        existing = set()
        chain = []
        c = parent_c
        while c < 0x0FFFFFF8:
            chain.append(c)
            c = fat_entries[c]
        for cl in chain:
            d = dir_clusters_data[cl]
            for off in range(0, len(d), 32):
                if d[off] == 0:
                    break
                if d[off] != 0xE5 and d[off+11] != 0x0F:
                    existing.add(bytes(d[off:off+11]))
        short_b = make_short(name, is_dir, existing)
        chk = short_chksum(short_b)
        needs_lfn = (short_b.decode('latin1', 'ignore').strip() != name.upper()) or (len(name) > 12)
        lfns = make_lfn(name, short_b, chk) if needs_lfn else []
        main_e = bytearray(32)
        main_e[0:11] = short_b
        main_e[11] = 0x10 if is_dir else 0x20
        dt_t, dt_d = 0x6000, 0x54D5
        struct.pack_into("<HHH", main_e, 14, dt_t, dt_d, dt_d)
        struct.pack_into("<H", main_e, 20, (start_c >> 16) & 0xFFFF)
        struct.pack_into("<HH", main_e, 22, dt_t, dt_d)
        struct.pack_into("<HI", main_e, 26, start_c & 0xFFFF, sz)
        all_e = lfns + [main_e]
        needed = len(all_e)
        placed = False
        for cl in chain:
            d = dir_clusters_data[cl]
            free_cnt, start_off = 0, 0
            for off in range(0, len(d), 32):
                if d[off] in (0, 0xE5):
                    if free_cnt == 0:
                        start_off = off
                    free_cnt += 1
                    if free_cnt == needed:
                        for i, e in enumerate(all_e):
                            d[start_off + i*32 : start_off + (i+1)*32] = e
                        placed = True
                        break
                else:
                    free_cnt = 0
            if placed:
                break
        if not placed:
            new_c = allocate_dir_clus()
            fat_entries[chain[-1]] = new_c
            fat_entries[new_c] = 0x0FFFFFFF
            d = dir_clusters_data[new_c]
            for i, e in enumerate(all_e):
                d[i*32 : (i+1)*32] = e

    def mkdir_c(parent_c, name):
        nc = allocate_dir_clus()
        d = dir_clusters_data[nc]
        dt_t, dt_d = 0x6000, 0x54D5
        dot = bytearray(32); dot[0:11] = b".          "; dot[11] = 0x10
        struct.pack_into("<HHH", dot, 14, dt_t, dt_d, dt_d)
        struct.pack_into("<H", dot, 20, (nc >> 16) & 0xFFFF)
        struct.pack_into("<HH", dot, 22, dt_t, dt_d)
        struct.pack_into("<HI", dot, 26, nc & 0xFFFF, 0)
        d[0:32] = dot
        dotdot = bytearray(32); dotdot[0:11] = b"..         "; dotdot[11] = 0x10
        pe = parent_c if parent_c != 2 else 0
        struct.pack_into("<HHH", dotdot, 14, dt_t, dt_d, dt_d)
        struct.pack_into("<H", dotdot, 20, (pe >> 16) & 0xFFFF)
        struct.pack_into("<HH", dotdot, 22, dt_t, dt_d)
        struct.pack_into("<HI", dotdot, 26, pe & 0xFFFF, 0)
        d[32:64] = dotdot
        add_ent(parent_c, name, is_dir=True, start_c=nc, sz=0)
        return nc

    file_allocations = []
    def register_file(parent_c, name, local_path):
        sz = os.path.getsize(local_path)
        if sz == 0:
            sc = 0
        else:
            num_c = math.ceil(sz / cluster_bytes)
            sc = allocate_file_clusters(num_c)
        add_ent(parent_c, name, is_dir=False, start_c=sc, sz=sz)
        if sz > 0:
            file_allocations.append((sc, local_path, sz))

    def scan_dir(parent_c, local_path):
        for item in sorted(os.listdir(local_path)):
            ip = os.path.join(local_path, item)
            if os.path.isdir(ip):
                nc = mkdir_c(parent_c, item)
                scan_dir(nc, ip)
            else:
                register_file(parent_c, item, ip)

    # Pre-cálculo de capacidad requerida antes de la asignación GPT
    total_raw_sz = 0
    estimated_clusters = 3
    for root, _, files in os.walk(work_dir):
        for f in files:
            try:
                fsz = os.path.getsize(os.path.join(root, f))
                total_raw_sz += fsz
                estimated_clusters += math.ceil(fsz / cluster_bytes) if fsz > 0 else 0
            except:
                pass

    estimated_clusters = int(estimated_clusters * 1.05) + 100
    if estimated_clusters > total_clusters:
        raise InsufficientCapacityError(
            f"El catálogo de archivos a sintetizar ({round(total_raw_sz / (1024**3), 2)} GB, ~{estimated_clusters} clústeres) "
            f"supera la capacidad máxima de la partición ({round((total_clusters * cluster_bytes) / (1024**3), 2)} GB, {total_clusters} clústeres) "
            f"para el modo '{target_mode}'. Seleccione un modo con mayor capacidad."
        )

    for fname in sorted(os.listdir(work_dir)):
        fp = os.path.join(work_dir, fname)
        if os.path.isdir(fp):
            nc = mkdir_c(2, fname)
            scan_dir(nc, fp)
        else:
            register_file(2, fname, fp)

    file_allocations.sort(key=lambda x: x[0])
    file_map = {sc: (path, sz) for sc, path, sz in file_allocations}
    buf_size = 2 * 1024 * 1024
    total_data_bytes = sum(sz for _, _, sz in file_allocations)
    bytes_copied = 0
    t0_write = time.time()
    last_cb = 0

    with open(dst_img, "wb") as f_out, open(src_img, "rb") as f_src:
        f_src.seek(0)
        first_81mb = bytearray(f_src.read(84934656))
        
        part_entries_offset = 2 * 512
        p4_offset = part_entries_offset + (4 * 128)
        struct.pack_into("<Q", first_81mb, p4_offset + 40, USERDATA_END_LBA)
        
        part_entries_bytes = bytes(first_81mb[part_entries_offset : part_entries_offset + (128 * 128)])
        part_crc32 = zlib.crc32(part_entries_bytes) & 0xFFFFFFFF
        
        struct.pack_into("<Q", first_81mb, 512 + 32, TOTAL_SECTORS - 1)
        struct.pack_into("<Q", first_81mb, 512 + 48, TOTAL_SECTORS - 34)
        struct.pack_into("<I", first_81mb, 512 + 88, part_crc32)
        
        struct.pack_into("<I", first_81mb, 512 + 16, 0)
        hdr_crc32 = zlib.crc32(bytes(first_81mb[512 : 512 + 92])) & 0xFFFFFFFF
        struct.pack_into("<I", first_81mb, 512 + 16, hdr_crc32)
        
        struct.pack_into("<I", first_81mb, 0x1BE + 12, min(TOTAL_SECTORS - 1, 0xFFFFFFFF))
        f_out.write(first_81mb)
        
        vbr = bytearray(512)
        vbr[0:3] = b"\xEB\x58\x90"; vbr[3:11] = b"MSWIN4.1"
        struct.pack_into("<HBHBHHBHHHII", vbr, 11,
            sector_size, sec_per_clus, reserved_sectors, num_fats, 0, 0, 0xF8, 0, 63, 255, part_start_sector, part_sectors
        )
        struct.pack_into("<IHHIHH", vbr, 36, fat_size_sectors, 0, 0, 2, 1, 6)
        vbr[64] = 0x80; vbr[66] = 0x29
        struct.pack_into("<I", vbr, 67, 0x20220707)
        vbr[71:82] = b"GAMESTICK  "
        vbr[82:90] = b"FAT32   "
        vbr[510:512] = b"\x55\xAA"
        
        fsi = bytearray(512)
        struct.pack_into("<I", fsi, 0, 0x41615252)
        struct.pack_into("<I", fsi, 484, 0x61417272)
        free_c = total_clusters - (allocated_clusters - 2)
        struct.pack_into("<II", fsi, 488, free_c, allocated_clusters)
        struct.pack_into("<I", fsi, 508, 0xAA550000)
        
        f_out.write(vbr); f_out.write(fsi); f_out.write(bytearray(4 * 512)); f_out.write(vbr); f_out.write(fsi)
        f_out.write(bytearray((reserved_sectors - 8) * 512))
        
        fat_b = bytearray(fat_size_sectors * 512)
        for i, v in enumerate(fat_entries):
            struct.pack_into("<I", fat_b, i*4, v & 0x0FFFFFFF)
        f_out.write(fat_b); f_out.write(fat_b)
        
        curr_c = 2
        while curr_c < allocated_clusters:
            if curr_c in dir_clusters_data:
                f_out.write(dir_clusters_data[curr_c])
                curr_c += 1
            elif curr_c in file_map:
                fpath, fsz = file_map[curr_c]
                num_c = math.ceil(fsz / cluster_bytes)
                with open(fpath, "rb") as fh:
                    copied = 0
                    while copied < fsz:
                        chunk = fh.read(min(buf_size, fsz - copied))
                        if not chunk:
                            break
                        f_out.write(chunk)
                        copied += len(chunk)
                        bytes_copied += len(chunk)
                        
                        now = time.time()
                        if progress_cb and (now - last_cb >= 0.15 or bytes_copied == total_data_bytes):
                            last_cb = now
                            elapsed = max(0.05, now - t0_write)
                            speed_mb = (bytes_copied / (1024*1024)) / elapsed
                            pct = 45.0 + ((bytes_copied / max(1, total_data_bytes)) * 53.0)
                            rem_bytes = max(0, total_data_bytes - bytes_copied)
                            eta_s = rem_bytes / (speed_mb * 1024 * 1024) if speed_mb > 0 else 0
                            progress_cb(pct, "Sintetizando imagen de disco Rockchip GPT...", speed_mb, eta_s, bytes_copied, total_data_bytes)
                            
                    cluster_rem = (num_c * cluster_bytes) - fsz
                    if cluster_rem > 0:
                        f_out.write(bytearray(cluster_rem))
                curr_c += num_c
            else:
                f_out.write(bytearray(cluster_bytes))
                curr_c += 1
                
        userdata_end_byte = (USERDATA_END_LBA + 1) * 512
        rem_bytes = userdata_end_byte - f_out.tell()
        if rem_bytes > 0:
            zero_chunk = bytearray(1024 * 1024)
            while rem_bytes > 0:
                w = min(rem_bytes, len(zero_chunk))
                f_out.write(zero_chunk[:w])
                rem_bytes -= w
                
        f_out.write(part_entries_bytes)
        bk_hdr = bytearray(first_81mb[512 : 512 + 512])
        struct.pack_into("<Q", bk_hdr, 24, TOTAL_SECTORS - 1)
        struct.pack_into("<Q", bk_hdr, 32, 1)
        struct.pack_into("<Q", bk_hdr, 72, TOTAL_SECTORS - 33)
        struct.pack_into("<I", bk_hdr, 16, 0)
        bk_hdr_crc = zlib.crc32(bytes(bk_hdr[:92])) & 0xFFFFFFFF
        struct.pack_into("<I", bk_hdr, 16, bk_hdr_crc)
        f_out.write(bk_hdr)
