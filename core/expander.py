"""
GameStick Studio - MicroSD Partition Expander
Extiende la partición de juegos de la tarjeta MicroSD al 100% de su capacidad física.
Resistente a diferentes idiomas y con control de timeouts.
"""
import subprocess

def expand_sd_partition(disk_number, partition_number=1):
    """
    Extiende la partición al máximo disponible sin borrar juegos ni arranque.
    Valida parámetros y el código de salida de diskpart.
    """
    try:
        d_num = int(disk_number)
        p_num = int(partition_number)
        if d_num < 0 or p_num < 0:
            raise ValueError("El número de disco y de partición deben ser enteros no negativos.")
    except (TypeError, ValueError) as e:
        raise ValueError(f"Parámetros inválidos para expand_sd_partition: {e}")

    script = f"""select disk {d_num}
select partition {p_num}
extend
"""
    creation_flags = 0x08000000  # CREATE_NO_WINDOW
    try:
        res = subprocess.run(
            ["diskpart"],
            input=script,
            text=True,
            capture_output=True,
            creationflags=creation_flags,
            timeout=30
        )
    except (subprocess.TimeoutExpired, Exception):
        return False

    out = res.stdout.lower() if res.stdout else ""
    err = res.stderr.lower() if res.stderr else ""

    if res.returncode != 0 or "error" in err or "virtual disk service error" in out:
        return False

    # Éxito por código de salida y ausencia de errores o presencia de palabras clave multilingüe
    success_indicators = ["correctamente", "successfully", "éxito", "erfolgreich", "succès"]
    if any(ind in out for ind in success_indicators):
        return True

    # Si diskpart retornó 0 y no hay errores en salida
    return ("error" not in out and "falló" not in out and "failed" not in out)
