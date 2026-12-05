# 🎮 GameStick Studio (Open Source)

Herramienta de ingeniería de sistemas de código abierto para **análisis de imágenes de firmware (MBR/GPT)**, **downsizing inteligente (64 GB → 32 GB / 16 GB)** y **flasheo directo de bajo nivel estilo balenaEtcher** con verificación física SHA-256 sin caché RAM.

---

## ✨ Capacidades Nivel Balena

1. **Motor Win32 Raw I/O (`core/win32_raw_io.py`):**
   * Abre `\\.\PhysicalDriveN` con `FILE_FLAG_NO_BUFFERING | FILE_FLAG_WRITE_THROUGH` para garantizar que la escritura y verificación lean el **silicio real de la MicroSD** y nunca la caché RAM de Windows.
   * Bloquea y desmonta volúmenes con `FSCTL_LOCK_VOLUME` + `FSCTL_DISMOUNT_VOLUME` durante toda la grabación (evita `Error 5: Access Denied`) y expulsa por hardware con `IOCTL_STORAGE_EJECT_MEDIA`.
2. **Streaming Directo de Imágenes Comprimidas (`core/image_stream.py`):**
   * Graba directo desde **`.img`, `.img.gz`, `.img.xz`, `.img.bz2` y `.zip`** en streaming con detección por *magic bytes* y alineación automática a sectores de 512 bytes (cero descompresión previa en disco).
3. **Verificación 1-Pasada por Bloques + Multi-SD (`core/flasher.py`):**
   * Calcula SHA-256 por bloque de 2 MB y SHA-256 global **durante la escritura**; en verificación solo lee la MicroSD física (**2× menos I/O de disco**).
   * Soporte **Multi-SD en paralelo** (`flash_image_to_multiple_drives`) aislando fallas por tarjeta.
4. **Protección Antidesastres & Perfiles Extensibles (`core/detector.py`, `profiles/*.json`):**
   * Bloqueo estricto de discos `C:`, `D:` y unidades >600 GB.
   * Detección automática de placas **Allwinner (MBR)** y **Rockchip (GPT)** + perfiles JSON extensibles (`profiles/`).

---

## 🚀 Instalación y Uso

```bash
git clone https://github.com/joak1267/GameStick-Studio.git
cd GameStick-Studio
pip install -r requirements.txt

# Ejecutar tests unitarios
python -m unittest discover -s tests -v

# Iniciar aplicación (en Windows ejecutar como Administrador para flasheo físico)
python main.py
```

---

## 📁 Estructura del Proyecto

```text
GameStickStudio/
├── main.py
├── core/
│   ├── detector.py       # Parseo binario MBR/GPT y detección de SoCs
│   ├── engine.py         # Motor de downsizing y limpieza de particiones
│   ├── image_stream.py   # Streaming .img / .gz / .xz / .bz2 / .zip + alineación 512B
│   ├── win32_raw_io.py   # CreateFileW NO_BUFFERING, LOCK/DISMOUNT, EJECT, UAC
│   ├── flasher.py        # Grabador 1-pasada SHA-256 + Multi-SD paralelo
│   ├── expander.py       # Auto-expansión de volumen
│   ├── profiles.py       # Cargador de perfiles JSON
│   └── errors.py         # Jerarquía de excepciones seguras
├── profiles/             # Perfiles de hardware (Allwinner MBR, Rockchip GPT, R39 Max)
├── gui/app.py            # Interfaz gráfica asíncrona en CustomTkinter
└── tests/                # Suite de tests unitarios (unittest)
```

---

## 📜 Licencia

MIT License — **Joaquín Gil Apesteguia** · [GitHub](https://github.com/joak1267) · [Portafolio](https://portafolio-joa-tech.vercel.app/)
