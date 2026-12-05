"""
GameStick Studio - Unified Exception Hierarchy
Módulo centralizado de excepciones para control de errores y seguridad de datos.
"""

class GameStickError(Exception):
    """Excepción base para todos los errores de GameStick Studio."""
    pass

class UnsafeDriveError(GameStickError, PermissionError):
    """
    Lanzada cuando se intenta operar sobre una unidad que no fue verificada,
    no se encuentra en la lista de dispositivos extraíbles, o contiene particiones
    de sistema protegidas (C:, D: o discos > 600 GB).
    """
    pass

class DriveTooSmallError(GameStickError, ValueError):
    """
    Lanzada cuando la capacidad física de la MicroSD o unidad destino
    es inferior al tamaño de la imagen que se pretende grabar.
    """
    pass

class CorruptImageError(GameStickError, ValueError):
    """
    Lanzada cuando un archivo de imagen de entrada está truncado, carece de firmas
    válidas de particionado (MBR/GPT) o tiene estructuras de datos dañadas.
    """
    pass

class InsufficientCapacityError(GameStickError, ValueError):
    """
    Lanzada cuando el catálogo de archivos y ROMs a sintetizar excede
    la capacidad máxima de clústeres disponible en la partición destino.
    """
    pass

class ToolExecutionError(GameStickError, RuntimeError):
    """
    Lanzada cuando una herramienta externa (7-Zip, PowerShell, diskpart)
    falla con un código de error distinto de cero o se agota su tiempo de espera.
    """
    pass

class VerificationError(GameStickError):
    """
    Lanzada cuando los datos leídos de la MicroSD no coinciden
    bit a bit con la imagen fuente durante la verificación criptográfica SHA-256.
    """
    pass
