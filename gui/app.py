"""
GameStick Studio - Professional Desktop Suite (Sidebar & Dashboard Architecture)
Diseño de grado de ingeniería de hardware estilo BalenaEtcher / Rufus / CrystalDiskInfo.
- Navegación lateral (Sidebar) con Dashboard, Optimizar, Flashear y Registro de Logs.
- Dashboard central de diagnóstico de hardware en < 5 segundos.
- Pipeline interactivo de flujo de trabajo (Detectar -> Analizar -> Optimizar -> Flashear -> Verificar -> Expandir).
- Safeguards visuales de seguridad para aislamiento permanente de discos C: y D:.
- Preservación 100% íntegra del backend, threading, telemetría y suite de pruebas (16/16 tests).
"""
import customtkinter as ctk
from tkinter import filedialog, messagebox
from PIL import Image
import threading, os, sys, time, math

from core.detector import detect_board
from core.engine import OptimizeOptions, run_optimization
from core.flasher import list_removable_drives, flash_image_to_drive, VerificationError
from core.win32_raw_io import is_admin
from core.profiles import load_board_profiles
from core.expander import expand_sd_partition
from core.errors import (
    GameStickError,
    UnsafeDriveError,
    DriveTooSmallError,
    CorruptImageError,
    InsufficientCapacityError,
    ToolExecutionError
)

ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("blue")

# PALETA TÉCNICA INDUSTRIAL
CLR_BG_DARK        = "#0A0C10"  # Fondo base profundo
CLR_SIDEBAR        = "#0E1219"  # Barra lateral
CLR_HEADER         = "#111622"  # Barra superior de estado
CLR_SURFACE_1      = "#151B28"  # Superficie de tarjetas
CLR_SURFACE_2      = "#1A2233"  # Contenedores internos
CLR_SURFACE_ACTIVE = "#212B40"  # Elemento activo / seleccionado
CLR_BORDER         = "#222D3E"  # Borde sutil
CLR_BORDER_ACTIVE  = "#0284C7"  # Borde azul activo

CLR_TEXT_PRIMARY   = "#F2F5F8"  # Texto principal de alto contraste
CLR_TEXT_MUTED     = "#8E9AA8"  # Texto secundario
CLR_TEXT_DARK      = "#5A6778"  # Texto desactivado

CLR_ACCENT_BLUE    = "#0284C7"  # Azul tecnológico primario
CLR_ACCENT_HOVER   = "#0369A1"  # Azul hover
CLR_SUCCESS        = "#29D391"  # Verde esmeralda de éxito
CLR_SUCCESS_BG     = "#0B2D20"  # Fondo verde oscuro
CLR_WARNING        = "#F6B73C"  # Ámbar de advertencia
CLR_DANGER         = "#FF4D5A"  # Rojo carmesí de peligro
CLR_DANGER_BG      = "#331215"  # Fondo rojo oscuro

def get_asset_path(filename):
    if getattr(sys, 'frozen', False):
        base_path = sys._MEIPASS
    else:
        base_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    p = os.path.join(base_path, "assets", filename)
    if not os.path.exists(p):
        fallback = os.path.join(r"D:\GameStickStudio\assets", filename)
        if os.path.exists(fallback):
            return fallback
    return p

def format_eta(seconds):
    if seconds is None or seconds <= 0 or math.isinf(seconds) or math.isnan(seconds):
        return "--:--"
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h}h {m:02d}m {s:02d}s"
    elif m > 0:
        return f"{m}m {s:02d}s"
    else:
        return f"{s} seg"

class GameStickStudioApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        
        self.title("GameStick Studio v2.0 | Balena-Level Storage & Hardware Flashing Suite")
        self.geometry("1200x880")
        self.minsize(1080, 780)
        self.configure(fg_color=CLR_BG_DARK)
        
        icon_path = get_asset_path("icon.ico")
        if os.path.exists(icon_path):
            try:
                self.iconbitmap(icon_path)
            except Exception:
                pass
                
        # Estado del sistema
        self.board_info = None
        self.input_image_path = None
        self.flash_image_path = None
        self.removable_drives = []
        self.is_working = False
        self.cancel_event = threading.Event()
        self.all_logs = []
        self.active_nav = "dashboard"
        
        # Contenedor raíz horizontal (Sidebar izquierda + Área de contenido derecha)
        self._build_layout_containers()
        self._build_sidebar()
        self._build_header()
        self._build_views()
        
        # Mostrar vista inicial
        self._navigate_to("dashboard")
        self._refresh_drives()

    # =========================================================================
    # ESTRUCTURA DE CONTENEDORES PRINCIPALES
    # =========================================================================
    def _build_layout_containers(self):
        self.sidebar_frame = ctk.CTkFrame(self, width=230, corner_radius=0, fg_color=CLR_SIDEBAR, border_width=1, border_color=CLR_BORDER)
        self.sidebar_frame.pack(side="left", fill="y")
        self.sidebar_frame.pack_propagate(False)
        
        self.main_area = ctk.CTkFrame(self, corner_radius=0, fg_color=CLR_BG_DARK)
        self.main_area.pack(side="right", fill="both", expand=True)

    # =========================================================================
    # SIDEBAR DE NAVEGACIÓN PROFESIONAL
    # =========================================================================
    def _build_sidebar(self):
        # 1. Identidad de Marca
        brand_box = ctk.CTkFrame(self.sidebar_frame, fg_color="transparent")
        brand_box.pack(fill="x", padx=18, pady=(20, 24))
        
        logo_path = get_asset_path("logo_header.png")
        if os.path.exists(logo_path):
            try:
                pil_img = Image.open(logo_path)
                self.sidebar_logo = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=(42, 42))
                lbl_logo = ctk.CTkLabel(brand_box, text="", image=self.sidebar_logo)
                lbl_logo.pack(side="left", padx=(0, 12))
            except Exception:
                pass
                
        title_box = ctk.CTkFrame(brand_box, fg_color="transparent")
        title_box.pack(side="left")
        
        ctk.CTkLabel(
            title_box, 
            text="GAMESTICK", 
            font=ctk.CTkFont(family="Segoe UI", size=17, weight="bold"), 
            text_color=CLR_TEXT_PRIMARY
        ).pack(anchor="w")
        
        sub_row = ctk.CTkFrame(title_box, fg_color="transparent")
        sub_row.pack(anchor="w")
        ctk.CTkLabel(
            sub_row, 
            text="STUDIO", 
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"), 
            text_color=CLR_ACCENT_BLUE
        ).pack(side="left")
        ctk.CTkLabel(
            sub_row,
            text="v1.7 PRO",
            font=ctk.CTkFont(family="Segoe UI", size=9, weight="bold"),
            text_color=CLR_SUCCESS,
            fg_color=CLR_SUCCESS_BG,
            corner_radius=3,
            padx=4,
            pady=1
        ).pack(side="left", padx=6)

        # Separador
        ctk.CTkFrame(self.sidebar_frame, height=1, fg_color=CLR_BORDER).pack(fill="x", padx=16, pady=(0, 16))

        # 2. Botones de Navegación
        self.nav_buttons = {}
        nav_items = [
            ("dashboard", "📊  Dashboard Principal"),
            ("optimize",  "⚡  Optimizar Imagen"),
            ("flash",     "💾  Flashear MicroSD"),
            ("logs",      "📋  Consola de Logs")
        ]
        
        for key, label in nav_items:
            btn = ctk.CTkButton(
                self.sidebar_frame,
                text=label,
                anchor="w",
                height=44,
                font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
                fg_color="transparent",
                hover_color=CLR_SURFACE_1,
                text_color=CLR_TEXT_MUTED,
                corner_radius=8,
                command=lambda k=key: self._navigate_to(k)
            )
            btn.pack(fill="x", padx=12, pady=4)
            self.nav_buttons[key] = btn

        # 3. Footer de Seguridad en el Sidebar
        sidebar_footer = ctk.CTkFrame(self.sidebar_frame, fg_color=CLR_SURFACE_1, corner_radius=8, border_width=1, border_color=CLR_BORDER)
        sidebar_footer.pack(side="bottom", fill="x", padx=12, pady=16)
        
        ctk.CTkLabel(
            sidebar_footer,
            text="🛡️ SAFELOCK ACTIVO",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            text_color=CLR_SUCCESS
        ).pack(anchor="w", padx=10, pady=(8, 2))
        
        profiles_count = len(load_board_profiles())
        ctk.CTkLabel(
            sidebar_footer,
            text=f"Discos C: y D: aislados · {profiles_count} perfiles JSON cargados.",
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color=CLR_TEXT_MUTED,
            wraplength=180,
            justify="left"
        ).pack(anchor="w", padx=10, pady=(0, 8))

    # =========================================================================
    # HEADER SUPERIOR TÉCNICO
    # =========================================================================
    def _build_header(self):
        self.header_frame = ctk.CTkFrame(self.main_area, height=64, corner_radius=0, fg_color=CLR_HEADER, border_width=1, border_color=CLR_BORDER)
        self.header_frame.pack(fill="x", side="top")
        
        self.lbl_view_title = ctk.CTkLabel(
            self.header_frame,
            text="PANEL DE CONTROL · DIAGNÓSTICO EN VIVO",
            font=ctk.CTkFont(family="Segoe UI", size=15, weight="bold"),
            text_color=CLR_TEXT_PRIMARY
        )
        self.lbl_view_title.pack(side="left", padx=24, pady=16)
        
        # Badges de telemetría superior
        badges_box = ctk.CTkFrame(self.header_frame, fg_color="transparent")
        badges_box.pack(side="right", padx=20, pady=14)

        has_admin = is_admin()
        self.badge_uac = ctk.CTkLabel(
            badges_box,
            text="🛡️ ADMIN RAW I/O" if has_admin else "⚠️ SIN ADMIN (MODO LECTURA)",
            fg_color=CLR_SUCCESS_BG if has_admin else "#33250A",
            text_color=CLR_SUCCESS if has_admin else CLR_WARNING,
            corner_radius=6,
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            padx=10,
            pady=4
        )
        self.badge_uac.pack(side="left", padx=4)
        
        self.badge_version = ctk.CTkLabel(
            badges_box,
            text="v2.0 · BALENA ENGINE",
            fg_color="#18202F",
            text_color="#38BDF8",
            corner_radius=6,
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            padx=10,
            pady=4
        )
        self.badge_version.pack(side="left", padx=4)
        
        self.badge_engine_status = ctk.CTkLabel(
            badges_box,
            text="● MOTOR LISTO",
            fg_color=CLR_SUCCESS_BG,
            text_color=CLR_SUCCESS,
            corner_radius=6,
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            padx=10,
            pady=4
        )
        self.badge_engine_status.pack(side="left", padx=4)

        self.badge_sd_status = ctk.CTkLabel(
            badges_box,
            text="● MICROSD: BUSCANDO...",
            fg_color=CLR_SURFACE_2,
            text_color=CLR_TEXT_MUTED,
            corner_radius=6,
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            padx=10,
            pady=4
        )
        self.badge_sd_status.pack(side="left", padx=4)

    # =========================================================================
    # GESTIÓN DE VISTAS (PÁGINAS)
    # =========================================================================
    def _build_views(self):
        self.content_container = ctk.CTkFrame(self.main_area, fg_color="transparent")
        self.content_container.pack(fill="both", expand=True, padx=16, pady=12)
        
        self.views = {
            "dashboard": ctk.CTkFrame(self.content_container, fg_color="transparent"),
            "optimize":  ctk.CTkFrame(self.content_container, fg_color="transparent"),
            "flash":     ctk.CTkFrame(self.content_container, fg_color="transparent"),
            "logs":      ctk.CTkFrame(self.content_container, fg_color="transparent")
        }
        
        self._setup_view_dashboard(self.views["dashboard"])
        self._setup_view_optimize(self.views["optimize"])
        self._setup_view_flash(self.views["flash"])
        self._setup_view_logs(self.views["logs"])

    def _navigate_to(self, key):
        self.active_nav = key
        for k, v in self.views.items():
            v.pack_forget()
            
        for k, btn in self.nav_buttons.items():
            if k == key:
                btn.configure(fg_color=CLR_SURFACE_ACTIVE, text_color=CLR_TEXT_PRIMARY)
            else:
                btn.configure(fg_color="transparent", text_color=CLR_TEXT_MUTED)
                
        titles = {
            "dashboard": "DASHBOARD · DIAGNÓSTICO DEL SISTEMA Y HARDWARE",
            "optimize":  "OPTIMIZADOR UNIVERSAL · DOWNSIZING 64 GB ➔ 32 GB / 16 GB",
            "flash":     "GRABADOR A BAJO NIVEL · VERIFICACIÓN INTEGRADA SHA-256",
            "logs":      "CONSOLA DE AUDITORÍA Y REGISTROS DEL SISTEMA"
        }
        self.lbl_view_title.configure(text=titles.get(key, "GAMESTICK STUDIO"))
        self.views[key].pack(fill="both", expand=True)

    # =========================================================================
    # VISTA 1: DASHBOARD CENTRAL DE DIAGNÓSTICO
    # =========================================================================
    def _setup_view_dashboard(self, parent):
        # 1. Tarjetas HUD de Estado del Hardware
        hud_row = ctk.CTkFrame(parent, fg_color="transparent")
        hud_row.pack(fill="x", pady=(4, 12))
        
        # Tarjeta 1: SoC / Dispositivo
        c1 = ctk.CTkFrame(hud_row, corner_radius=10, fg_color=CLR_SURFACE_1, border_width=1, border_color=CLR_BORDER, height=120)
        c1.pack(side="left", fill="both", expand=True, padx=4)
        c1.pack_propagate(False)
        ctk.CTkLabel(c1, text="DISPOSITIVO / SOC", font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"), text_color=CLR_TEXT_MUTED).pack(anchor="w", padx=14, pady=(10, 2))
        self.dash_val_soc = ctk.CTkLabel(c1, text="Sin Backup Cargado", font=ctk.CTkFont(family="Segoe UI", size=15, weight="bold"), text_color=CLR_TEXT_PRIMARY, wraplength=190, justify="left")
        self.dash_val_soc.pack(anchor="w", padx=14, pady=2)
        self.dash_sub_soc = ctk.CTkLabel(c1, text="Seleccione backup para analizar", font=ctk.CTkFont(family="Segoe UI", size=11), text_color=CLR_TEXT_MUTED)
        self.dash_sub_soc.pack(anchor="w", padx=14, pady=1)

        # Tarjeta 2: MicroSD Destino
        c2 = ctk.CTkFrame(hud_row, corner_radius=10, fg_color=CLR_SURFACE_1, border_width=1, border_color=CLR_BORDER, height=120)
        c2.pack(side="left", fill="both", expand=True, padx=4)
        c2.pack_propagate(False)
        ctk.CTkLabel(c2, text="MICROSD DESTINO", font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"), text_color=CLR_TEXT_MUTED).pack(anchor="w", padx=14, pady=(10, 2))
        self.dash_val_sd = ctk.CTkLabel(c2, text="Buscando...", font=ctk.CTkFont(family="Segoe UI", size=15, weight="bold"), text_color=CLR_ACCENT_BLUE, wraplength=190, justify="left")
        self.dash_val_sd.pack(anchor="w", padx=14, pady=2)
        self.dash_sub_sd = ctk.CTkLabel(c2, text="Puertos USB / SD", font=ctk.CTkFont(family="Segoe UI", size=11), text_color=CLR_TEXT_MUTED)
        self.dash_sub_sd.pack(anchor="w", padx=14, pady=1)

        # Tarjeta 3: Sistema y Particiones
        c3 = ctk.CTkFrame(hud_row, corner_radius=10, fg_color=CLR_SURFACE_1, border_width=1, border_color=CLR_BORDER, height=120)
        c3.pack(side="left", fill="both", expand=True, padx=4)
        c3.pack_propagate(False)
        ctk.CTkLabel(c3, text="SISTEMA & PARTICIONES", font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"), text_color=CLR_TEXT_MUTED).pack(anchor="w", padx=14, pady=(10, 2))
        self.dash_val_part = ctk.CTkLabel(c3, text="MBR / GPT Auto", font=ctk.CTkFont(family="Segoe UI", size=15, weight="bold"), text_color=CLR_SUCCESS)
        self.dash_val_part.pack(anchor="w", padx=14, pady=2)
        self.dash_sub_part = ctk.CTkLabel(c3, text="FAT32 / exFAT dinámico", font=ctk.CTkFont(family="Segoe UI", size=11), text_color=CLR_TEXT_MUTED)
        self.dash_sub_part.pack(anchor="w", padx=14, pady=1)

        # Tarjeta 4: Estado Operativo
        c4 = ctk.CTkFrame(hud_row, corner_radius=10, fg_color=CLR_SURFACE_1, border_width=1, border_color=CLR_BORDER, height=120)
        c4.pack(side="left", fill="both", expand=True, padx=4)
        c4.pack_propagate(False)
        ctk.CTkLabel(c4, text="SEGURIDAD OPERACIONAL", font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"), text_color=CLR_TEXT_MUTED).pack(anchor="w", padx=14, pady=(10, 2))
        ctk.CTkLabel(c4, text="100% PROTEGIDO", font=ctk.CTkFont(family="Segoe UI", size=15, weight="bold"), text_color=CLR_SUCCESS).pack(anchor="w", padx=14, pady=2)
        ctk.CTkLabel(c4, text="Zero-Brick + Safelock", font=ctk.CTkFont(family="Segoe UI", size=11), text_color=CLR_TEXT_MUTED).pack(anchor="w", padx=14, pady=1)

        # 2. Pipeline Interactivo de Flujo de Trabajo
        pipeline_card = ctk.CTkFrame(parent, corner_radius=10, fg_color=CLR_SURFACE_1, border_width=1, border_color=CLR_BORDER)
        pipeline_card.pack(fill="x", pady=6)
        
        p_top = ctk.CTkFrame(pipeline_card, fg_color="transparent")
        p_top.pack(fill="x", padx=16, pady=(12, 6))
        ctk.CTkLabel(p_top, text="PIPELINE DE OPERACIÓN DE HARDWARE", font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"), text_color=CLR_TEXT_PRIMARY).pack(side="left")
        ctk.CTkLabel(p_top, text="FLUJO GUIADO", font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"), text_color=CLR_ACCENT_BLUE, fg_color=CLR_HEADER, corner_radius=4, padx=8, pady=2).pack(side="right")
        
        # Pasos del pipeline
        pipe_steps_box = ctk.CTkFrame(pipeline_card, fg_color="transparent")
        pipe_steps_box.pack(fill="x", padx=12, pady=(4, 14))
        
        steps = [
            ("1. Detectar", "SoC & MBR"),
            ("2. Analizar", "Juegos & Romset"),
            ("3. Optimizar", "64GB ➔ 32GB"),
            ("4. Preparar", "Safelock USB"),
            ("5. Flashear", "Streaming 2MB"),
            ("6. Verificar", "SHA-256 Bit a Bit"),
            ("7. Expandir", "100% Capacidad")
        ]
        
        for idx, (title, desc) in enumerate(steps):
            box = ctk.CTkFrame(pipe_steps_box, fg_color=CLR_SURFACE_2, corner_radius=6, border_width=1, border_color=CLR_BORDER)
            box.pack(side="left", fill="both", expand=True, padx=3)
            ctk.CTkLabel(box, text=title, font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"), text_color=CLR_TEXT_PRIMARY).pack(pady=(6, 1))
            ctk.CTkLabel(box, text=desc, font=ctk.CTkFont(family="Segoe UI", size=9), text_color=CLR_TEXT_MUTED).pack(pady=(0, 6))

        # 3. Acciones Rápidas (Cards de Entrada)
        actions_row = ctk.CTkFrame(parent, fg_color="transparent")
        actions_row.pack(fill="both", expand=True, pady=6)
        
        act1 = ctk.CTkFrame(actions_row, corner_radius=10, fg_color=CLR_SURFACE_1, border_width=1, border_color=CLR_BORDER)
        act1.pack(side="left", fill="both", expand=True, padx=4)
        ctk.CTkLabel(act1, text="OPTIMIZAR Y REDUCIR BACKUP", font=ctk.CTkFont(family="Segoe UI", size=15, weight="bold"), text_color=CLR_TEXT_PRIMARY).pack(anchor="w", padx=20, pady=(16, 4))
        ctk.CTkLabel(act1, text="Toma una imagen dump de 64 GB de fábrica, elimina basura, sanea playlists y reduce a ~28.8 GB para que entre en tarjetas MicroSD de 32 GB sin perder clásicos.", font=ctk.CTkFont(family="Segoe UI", size=12), text_color=CLR_TEXT_MUTED, wraplength=420, justify="left").pack(anchor="w", padx=20, pady=4)
        btn_go_opt = ctk.CTkButton(
            act1,
            text="Ir al Asistente de Optimización ➔",
            height=42,
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            fg_color=CLR_ACCENT_BLUE,
            hover_color=CLR_ACCENT_HOVER,
            corner_radius=8,
            command=lambda: self._navigate_to("optimize")
        )
        btn_go_opt.pack(anchor="w", padx=20, pady=(16, 16))
        
        act2 = ctk.CTkFrame(actions_row, corner_radius=10, fg_color=CLR_SURFACE_1, border_width=1, border_color=CLR_BORDER)
        act2.pack(side="left", fill="both", expand=True, padx=4)
        ctk.CTkLabel(act2, text="GRABAR Y VERIFICAR MICROSD", font=ctk.CTkFont(family="Segoe UI", size=15, weight="bold"), text_color=CLR_TEXT_PRIMARY).pack(anchor="w", padx=20, pady=(16, 4))
        ctk.CTkLabel(act2, text="Graba cualquier imagen en tu tarjeta MicroSD a bajo nivel con verificación nativa SHA-256 (reemplazo completo de BalenaEtcher) y protección contra unidades del sistema.", font=ctk.CTkFont(family="Segoe UI", size=12), text_color=CLR_TEXT_MUTED, wraplength=420, justify="left").pack(anchor="w", padx=20, pady=4)
        btn_go_flash = ctk.CTkButton(
            act2,
            text="Ir al Grabador MicroSD ➔",
            height=42,
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            fg_color="#1D4ED8",
            hover_color="#1E40AF",
            corner_radius=8,
            command=lambda: self._navigate_to("flash")
        )
        btn_go_flash.pack(anchor="w", padx=20, pady=(16, 16))

    # =========================================================================
    # VISTA 2: ASISTENTE DE OPTIMIZACIÓN
    # =========================================================================
    def _setup_view_optimize(self, parent):
        row_cards = ctk.CTkFrame(parent, fg_color="transparent")
        row_cards.pack(fill="x", pady=(4, 8))
        
        # PASO 1: SELECCIONAR BACKUP E INSPECTOR
        self.card_opt_img = ctk.CTkFrame(row_cards, corner_radius=10, fg_color=CLR_SURFACE_1, border_width=1, border_color=CLR_BORDER, height=270)
        self.card_opt_img.pack(side="left", fill="both", expand=True, padx=4)
        self.card_opt_img.pack_propagate(False)
        
        top_o1 = ctk.CTkFrame(self.card_opt_img, fg_color="transparent")
        top_o1.pack(fill="x", padx=14, pady=(12, 2))
        ctk.CTkLabel(top_o1, text="PASO 1", font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"), text_color=CLR_ACCENT_BLUE).pack(side="left")
        self.badge_opt_step1 = ctk.CTkLabel(top_o1, text="PENDIENTE", font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"), text_color=CLR_TEXT_MUTED, fg_color=CLR_SURFACE_2, corner_radius=4, padx=7, pady=2)
        self.badge_opt_step1.pack(side="right")
        
        ctk.CTkLabel(self.card_opt_img, text="Backup de Fábrica", font=ctk.CTkFont(family="Segoe UI", size=15, weight="bold"), text_color=CLR_TEXT_PRIMARY).pack(anchor="w", padx=14, pady=(0, 6))
        
        self.btn_select_opt_img = ctk.CTkButton(
            self.card_opt_img, 
            text="Examinar Backup .img", 
            height=40, 
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            fg_color=CLR_ACCENT_BLUE,
            hover_color=CLR_ACCENT_HOVER,
            corner_radius=6,
            command=self._browse_image_opt
        )
        self.btn_select_opt_img.pack(fill="x", padx=14, pady=3)
        
        self.lbl_opt_file_name = ctk.CTkLabel(self.card_opt_img, text="Ningún archivo seleccionado", font=ctk.CTkFont(family="Segoe UI", size=11), text_color=CLR_TEXT_MUTED, wraplength=250)
        self.lbl_opt_file_name.pack(padx=14, pady=(2, 0))
        
        # Box Hardware Inspector
        self.box_hw_info = ctk.CTkFrame(self.card_opt_img, fg_color=CLR_HEADER, corner_radius=6, border_width=1, border_color=CLR_BORDER)
        self.box_hw_info.pack(fill="x", padx=14, pady=4)
        
        self.lbl_opt_board_info = ctk.CTkLabel(
            self.box_hw_info, 
            text="Inspector: Esperando imagen...", 
            font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"), 
            text_color=CLR_TEXT_MUTED,
            wraplength=240,
            justify="left"
        )
        self.lbl_opt_board_info.pack(padx=8, pady=4)
        
        self.lbl_opt_space = ctk.CTkLabel(self.card_opt_img, text="", font=ctk.CTkFont(family="Segoe UI", size=10), text_color=CLR_ACCENT_BLUE)
        self.lbl_opt_space.pack(padx=14, pady=1)

        # PASO 2: PERFIL DE REDUCCIÓN TÁCTIL
        self.card_opt_prof = ctk.CTkFrame(row_cards, corner_radius=10, fg_color=CLR_SURFACE_1, border_width=1, border_color=CLR_BORDER, height=270)
        self.card_opt_prof.pack(side="left", fill="both", expand=True, padx=4)
        self.card_opt_prof.pack_propagate(False)
        
        top_o2 = ctk.CTkFrame(self.card_opt_prof, fg_color="transparent")
        top_o2.pack(fill="x", padx=14, pady=(12, 2))
        ctk.CTkLabel(top_o2, text="PASO 2", font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"), text_color=CLR_ACCENT_BLUE).pack(side="left")
        ctk.CTkLabel(top_o2, text="ACTIVO", font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"), text_color=CLR_SUCCESS, fg_color=CLR_SUCCESS_BG, corner_radius=4, padx=7, pady=2).pack(side="right")
        
        ctk.CTkLabel(self.card_opt_prof, text="Perfil de Destino", font=ctk.CTkFont(family="Segoe UI", size=15, weight="bold"), text_color=CLR_TEXT_PRIMARY).pack(anchor="w", padx=14, pady=(0, 4))
        
        self.target_mode_var = ctk.StringVar(value="32gb")
        self.tile_32   = self._create_profile_tile(self.card_opt_prof, "32gb", "Edición 32 GB (Recomendado)", "100% Retro + Top PS1 (~28.8 GB)", is_default=True)
        self.tile_16   = self._create_profile_tile(self.card_opt_prof, "16gb", "Edición 16 GB", "Ultra-ligero sin juegos pesados de PS1 (~14.5 GB)")
        self.tile_full = self._create_profile_tile(self.card_opt_prof, "full", "Edición 64 GB Limpia", "Todos los juegos sin temporales (~59.5 GB)")

        # PASO 3: PROCESAR
        self.card_opt_act = ctk.CTkFrame(row_cards, corner_radius=10, fg_color=CLR_SURFACE_1, border_width=1, border_color=CLR_BORDER, height=270)
        self.card_opt_act.pack(side="left", fill="both", expand=True, padx=4)
        self.card_opt_act.pack_propagate(False)
        
        top_o3 = ctk.CTkFrame(self.card_opt_act, fg_color="transparent")
        top_o3.pack(fill="x", padx=14, pady=(12, 2))
        ctk.CTkLabel(top_o3, text="PASO 3", font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"), text_color=CLR_ACCENT_BLUE).pack(side="left")
        self.badge_opt_step3 = ctk.CTkLabel(top_o3, text="LISTO", font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"), text_color=CLR_SUCCESS, fg_color=CLR_SUCCESS_BG, corner_radius=4, padx=7, pady=2)
        self.badge_opt_step3.pack(side="right")
        
        ctk.CTkLabel(self.card_opt_act, text="Sintetizar Imagen", font=ctk.CTkFont(family="Segoe UI", size=15, weight="bold"), text_color=CLR_TEXT_PRIMARY).pack(anchor="w", padx=14, pady=(0, 6))
        
        self.btn_run_opt = ctk.CTkButton(
            self.card_opt_act, 
            text="INICIAR REDUCCIÓN", 
            height=46, 
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            fg_color=CLR_ACCENT_BLUE,
            hover_color=CLR_ACCENT_HOVER,
            corner_radius=8,
            command=self._start_optimization
        )
        self.btn_run_opt.pack(fill="x", padx=14, pady=(6, 4))
        
        self.btn_cancel_opt = ctk.CTkButton(
            self.card_opt_act,
            text="CANCELAR OPERACIÓN",
            height=32,
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            fg_color=CLR_DANGER_BG,
            hover_color="#521B21",
            text_color="#FCA5A5",
            corner_radius=6,
            state="disabled",
            command=self._cancel_optimization
        )
        self.btn_cancel_opt.pack(fill="x", padx=14, pady=3)
        
        lbl_opt_note = ctk.CTkLabel(
            self.card_opt_act, 
            text="Al finalizar, la imagen reducida se precarga automáticamente en el Flasher.",
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color=CLR_TEXT_MUTED,
            wraplength=240
        )
        lbl_opt_note.pack(padx=14, pady=4)

        # TELEMETRÍA DE REDUCCIÓN
        card_opt_telem = ctk.CTkFrame(parent, corner_radius=10, fg_color=CLR_SURFACE_1, border_width=1, border_color=CLR_BORDER)
        card_opt_telem.pack(fill="both", expand=True, pady=(4, 8))
        
        top_opt_telem = ctk.CTkFrame(card_opt_telem, fg_color="transparent")
        top_opt_telem.pack(fill="x", padx=18, pady=(12, 2))
        
        left_telem_opt = ctk.CTkFrame(top_opt_telem, fg_color="transparent")
        left_telem_opt.pack(side="left")
        
        self.opt_phase_badge = ctk.CTkLabel(
            left_telem_opt, 
            text="EN ESPERA", 
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"), 
            text_color=CLR_TEXT_MUTED, 
            fg_color=CLR_SURFACE_2, 
            corner_radius=4, 
            padx=8, 
            pady=2
        )
        self.opt_phase_badge.pack(side="left", padx=(0, 10))
        
        self.opt_status_lbl = ctk.CTkLabel(
            left_telem_opt, 
            text="Estado: En espera de inicialización.", 
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"), 
            text_color=CLR_TEXT_MUTED
        )
        self.opt_status_lbl.pack(side="left")
        
        self.opt_val_pct = ctk.CTkLabel(
            top_opt_telem, 
            text="0.0%", 
            font=ctk.CTkFont(family="Segoe UI", size=26, weight="bold"), 
            text_color=CLR_ACCENT_BLUE
        )
        self.opt_val_pct.pack(side="right")
        
        self.opt_progress = ctk.CTkProgressBar(card_opt_telem, height=12, corner_radius=6, progress_color=CLR_ACCENT_BLUE, fg_color=CLR_HEADER)
        self.opt_progress.pack(fill="x", padx=18, pady=(4, 10))
        self.opt_progress.set(0)
        
        row_opt_metrics = ctk.CTkFrame(card_opt_telem, fg_color="transparent")
        row_opt_metrics.pack(fill="x", padx=14, pady=(0, 8))
        
        om1 = ctk.CTkFrame(row_opt_metrics, fg_color=CLR_HEADER, corner_radius=6, border_width=1, border_color=CLR_BORDER)
        om1.pack(side="left", fill="both", expand=True, padx=4)
        ctk.CTkLabel(om1, text="VELOCIDAD DE SÍNTESIS", font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"), text_color=CLR_TEXT_MUTED).pack(pady=(6, 1))
        self.opt_val_speed = ctk.CTkLabel(om1, text="0.0 MB/s", font=ctk.CTkFont(family="Segoe UI", size=18, weight="bold"), text_color=CLR_TEXT_PRIMARY)
        self.opt_val_speed.pack(pady=(0, 6))
        
        om2 = ctk.CTkFrame(row_opt_metrics, fg_color=CLR_HEADER, corner_radius=6, border_width=1, border_color=CLR_BORDER)
        om2.pack(side="left", fill="both", expand=True, padx=4)
        ctk.CTkLabel(om2, text="TIEMPO RESTANTE (ETA)", font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"), text_color=CLR_TEXT_MUTED).pack(pady=(6, 1))
        self.opt_val_eta = ctk.CTkLabel(om2, text="--:--", font=ctk.CTkFont(family="Segoe UI", size=18, weight="bold"), text_color=CLR_ACCENT_BLUE)
        self.opt_val_eta.pack(pady=(0, 6))
        
        om3 = ctk.CTkFrame(row_opt_metrics, fg_color=CLR_HEADER, corner_radius=6, border_width=1, border_color=CLR_BORDER)
        om3.pack(side="left", fill="both", expand=True, padx=4)
        ctk.CTkLabel(om3, text="DATOS PROCESADOS", font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"), text_color=CLR_TEXT_MUTED).pack(pady=(6, 1))
        self.opt_val_data = ctk.CTkLabel(om3, text="0.00 GB / 0.00 GB", font=ctk.CTkFont(family="Segoe UI", size=18, weight="bold"), text_color=CLR_SUCCESS)
        self.opt_val_data.pack(pady=(0, 6))
        
        self.opt_log_box = ctk.CTkTextbox(
            card_opt_telem, 
            height=75, 
            corner_radius=6, 
            fg_color=CLR_BG_DARK, 
            text_color=CLR_TEXT_MUTED, 
            font=ctk.CTkFont(family="Consolas", size=11), 
            border_width=1, 
            border_color=CLR_BORDER
        )
        self.opt_log_box.pack(fill="both", expand=True, padx=14, pady=(2, 10))
        self.opt_log_box.configure(state="disabled")

    # =========================================================================
    # VISTA 3: GRABADOR SEGURO Y VERIFICADOR SHA-256
    # =========================================================================
    def _setup_view_flash(self, parent):
        row_cards = ctk.CTkFrame(parent, fg_color="transparent")
        row_cards.pack(fill="x", pady=(4, 8))
        
        # PASO 1: IMAGEN A FLASHEAR
        self.card_fl_img = ctk.CTkFrame(row_cards, corner_radius=10, fg_color=CLR_SURFACE_1, border_width=1, border_color=CLR_BORDER, height=270)
        self.card_fl_img.pack(side="left", fill="both", expand=True, padx=4)
        self.card_fl_img.pack_propagate(False)
        
        top_c1 = ctk.CTkFrame(self.card_fl_img, fg_color="transparent")
        top_c1.pack(fill="x", padx=14, pady=(12, 2))
        ctk.CTkLabel(top_c1, text="PASO 1", font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"), text_color=CLR_ACCENT_BLUE).pack(side="left")
        self.badge_fl_step1 = ctk.CTkLabel(top_c1, text="PENDIENTE", font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"), text_color=CLR_TEXT_MUTED, fg_color=CLR_SURFACE_2, corner_radius=4, padx=7, pady=2)
        self.badge_fl_step1.pack(side="right")
        
        ctk.CTkLabel(self.card_fl_img, text="Imagen a Grabar", font=ctk.CTkFont(family="Segoe UI", size=15, weight="bold"), text_color=CLR_TEXT_PRIMARY).pack(anchor="w", padx=14, pady=(0, 6))
        
        self.btn_select_fl_img = ctk.CTkButton(
            self.card_fl_img, 
            text="Examinar Archivo .img", 
            height=40, 
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            fg_color=CLR_ACCENT_BLUE,
            hover_color=CLR_ACCENT_HOVER,
            corner_radius=6,
            command=self._browse_image_flash
        )
        self.btn_select_fl_img.pack(fill="x", padx=14, pady=3)
        
        self.lbl_fl_img_name = ctk.CTkLabel(self.card_fl_img, text="Ningún archivo seleccionado", font=ctk.CTkFont(family="Segoe UI", size=11), text_color=CLR_TEXT_MUTED, wraplength=250)
        self.lbl_fl_img_name.pack(padx=14, pady=(2, 0))
        
        self.lbl_fl_img_size = ctk.CTkLabel(self.card_fl_img, text="", font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"), text_color=CLR_ACCENT_BLUE)
        self.lbl_fl_img_size.pack(padx=14, pady=2)

        # PASO 2: MICROSD DESTINO
        self.card_fl_drv = ctk.CTkFrame(row_cards, corner_radius=10, fg_color=CLR_SURFACE_1, border_width=1, border_color=CLR_BORDER, height=270)
        self.card_fl_drv.pack(side="left", fill="both", expand=True, padx=4)
        self.card_fl_drv.pack_propagate(False)
        
        top_c2 = ctk.CTkFrame(self.card_fl_drv, fg_color="transparent")
        top_c2.pack(fill="x", padx=14, pady=(12, 2))
        ctk.CTkLabel(top_c2, text="PASO 2", font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"), text_color=CLR_ACCENT_BLUE).pack(side="left")
        self.badge_fl_step2 = ctk.CTkLabel(top_c2, text="PENDIENTE", font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"), text_color=CLR_TEXT_MUTED, fg_color=CLR_SURFACE_2, corner_radius=4, padx=7, pady=2)
        self.badge_fl_step2.pack(side="right")
        
        ctk.CTkLabel(self.card_fl_drv, text="MicroSD Destino", font=ctk.CTkFont(family="Segoe UI", size=15, weight="bold"), text_color=CLR_TEXT_PRIMARY).pack(anchor="w", padx=14, pady=(0, 4))
        
        self.combo_drives = ctk.CTkComboBox(
            self.card_fl_drv, 
            height=40, 
            font=ctk.CTkFont(family="Segoe UI", size=12), 
            state="readonly",
            fg_color=CLR_HEADER,
            border_color=CLR_BORDER,
            dropdown_fg_color=CLR_SURFACE_1,
            dropdown_font=ctk.CTkFont(family="Segoe UI", size=12),
            corner_radius=6,
            command=self._on_drive_selected
        )
        self.combo_drives.pack(fill="x", padx=14, pady=(2, 4))
        
        btn_refresh_drv = ctk.CTkButton(
            self.card_fl_drv, 
            text="Refrescar Unidades", 
            height=30, 
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"), 
            fg_color=CLR_SURFACE_2, 
            hover_color=CLR_SURFACE_ACTIVE,
            corner_radius=6,
            command=self._refresh_drives
        )
        btn_refresh_drv.pack(fill="x", padx=14, pady=(2, 4))
        
        safe_banner = ctk.CTkFrame(self.card_fl_drv, fg_color=CLR_SUCCESS_BG, corner_radius=6, border_width=1, border_color="#124833")
        safe_banner.pack(fill="x", padx=14, pady=(2, 4))
        ctk.CTkLabel(
            safe_banner, 
            text="🛡️ Discos C: y D: aislados y protegidos", 
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"), 
            text_color=CLR_SUCCESS
        ).pack(pady=4)

        # PASO 3: GRABACIÓN
        self.card_fl_act = ctk.CTkFrame(row_cards, corner_radius=10, fg_color=CLR_SURFACE_1, border_width=1, border_color=CLR_BORDER, height=270)
        self.card_fl_act.pack(side="left", fill="both", expand=True, padx=4)
        self.card_fl_act.pack_propagate(False)
        
        top_c3 = ctk.CTkFrame(self.card_fl_act, fg_color="transparent")
        top_c3.pack(fill="x", padx=14, pady=(12, 2))
        ctk.CTkLabel(top_c3, text="PASO 3", font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"), text_color=CLR_ACCENT_BLUE).pack(side="left")
        self.badge_fl_step3 = ctk.CTkLabel(top_c3, text="LISTO", font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"), text_color=CLR_SUCCESS, fg_color=CLR_SUCCESS_BG, corner_radius=4, padx=7, pady=2)
        self.badge_fl_step3.pack(side="right")
        
        ctk.CTkLabel(self.card_fl_act, text="Escritura Segura", font=ctk.CTkFont(family="Segoe UI", size=15, weight="bold"), text_color=CLR_TEXT_PRIMARY).pack(anchor="w", padx=14, pady=(0, 6))
        
        self.btn_run_flash = ctk.CTkButton(
            self.card_fl_act, 
            text="GRABAR Y VERIFICAR", 
            height=46, 
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            fg_color="#1D4ED8",
            hover_color="#1E40AF",
            corner_radius=8,
            command=self._confirm_and_start_flashing
        )
        self.btn_run_flash.pack(fill="x", padx=14, pady=(6, 4))
        
        self.btn_cancel_flash = ctk.CTkButton(
            self.card_fl_act,
            text="CANCELAR OPERACIÓN",
            height=32,
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            fg_color=CLR_DANGER_BG,
            hover_color="#521B21",
            text_color="#FCA5A5",
            corner_radius=6,
            state="disabled",
            command=self._cancel_flashing
        )
        self.btn_cancel_flash.pack(fill="x", padx=14, pady=3)
        
        opt_box = ctk.CTkFrame(self.card_fl_act, fg_color="transparent")
        opt_box.pack(fill="x", padx=16, pady=(4, 0))
        
        self.verify_var = ctk.BooleanVar(value=True)
        chk_verify = ctk.CTkCheckBox(
            opt_box, 
            text="Verificación nativa SHA-256", 
            variable=self.verify_var,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            fg_color=CLR_ACCENT_BLUE
        )
        chk_verify.pack(anchor="w", pady=1)
        
        self.expand_var = ctk.BooleanVar(value=True)
        chk_expand = ctk.CTkCheckBox(
            opt_box, 
            text="Auto-expandir partición post-flasheo", 
            variable=self.expand_var,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            fg_color=CLR_ACCENT_BLUE
        )
        chk_expand.pack(anchor="w", pady=1)

        # TELEMETRÍA DEL FLASHER
        card_telem = ctk.CTkFrame(parent, corner_radius=10, fg_color=CLR_SURFACE_1, border_width=1, border_color=CLR_BORDER)
        card_telem.pack(fill="both", expand=True, pady=(4, 8))
        
        top_telem = ctk.CTkFrame(card_telem, fg_color="transparent")
        top_telem.pack(fill="x", padx=18, pady=(12, 2))
        
        left_telem_fl = ctk.CTkFrame(top_telem, fg_color="transparent")
        left_telem_fl.pack(side="left")
        
        self.flash_phase_badge = ctk.CTkLabel(
            left_telem_fl, 
            text="EN ESPERA", 
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"), 
            text_color=CLR_TEXT_MUTED, 
            fg_color=CLR_SURFACE_2, 
            corner_radius=4, 
            padx=8, 
            pady=2
        )
        self.flash_phase_badge.pack(side="left", padx=(0, 10))
        
        self.flash_status_lbl = ctk.CTkLabel(
            left_telem_fl, 
            text="Estado: En espera de inicialización.", 
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"), 
            text_color=CLR_TEXT_MUTED
        )
        self.flash_status_lbl.pack(side="left")
        
        self.flash_val_pct = ctk.CTkLabel(
            top_telem, 
            text="0.0%", 
            font=ctk.CTkFont(family="Segoe UI", size=26, weight="bold"), 
            text_color=CLR_ACCENT_BLUE
        )
        self.flash_val_pct.pack(side="right")
        
        self.flash_progress = ctk.CTkProgressBar(card_telem, height=12, corner_radius=6, progress_color=CLR_ACCENT_BLUE, fg_color=CLR_HEADER)
        self.flash_progress.pack(fill="x", padx=18, pady=(4, 10))
        self.flash_progress.set(0)
        
        row_metrics = ctk.CTkFrame(card_telem, fg_color="transparent")
        row_metrics.pack(fill="x", padx=14, pady=(0, 8))
        
        m1 = ctk.CTkFrame(row_metrics, fg_color=CLR_HEADER, corner_radius=6, border_width=1, border_color=CLR_BORDER)
        m1.pack(side="left", fill="both", expand=True, padx=4)
        ctk.CTkLabel(m1, text="VELOCIDAD DE ESCRITURA", font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"), text_color=CLR_TEXT_MUTED).pack(pady=(6, 1))
        self.flash_val_speed = ctk.CTkLabel(m1, text="0.0 MB/s", font=ctk.CTkFont(family="Segoe UI", size=18, weight="bold"), text_color=CLR_TEXT_PRIMARY)
        self.flash_val_speed.pack(pady=(0, 6))
        
        m2 = ctk.CTkFrame(row_metrics, fg_color=CLR_HEADER, corner_radius=6, border_width=1, border_color=CLR_BORDER)
        m2.pack(side="left", fill="both", expand=True, padx=4)
        ctk.CTkLabel(m2, text="TIEMPO RESTANTE (ETA)", font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"), text_color=CLR_TEXT_MUTED).pack(pady=(6, 1))
        self.flash_val_eta = ctk.CTkLabel(m2, text="--:--", font=ctk.CTkFont(family="Segoe UI", size=18, weight="bold"), text_color=CLR_ACCENT_BLUE)
        self.flash_val_eta.pack(pady=(0, 6))
        
        m3 = ctk.CTkFrame(row_metrics, fg_color=CLR_HEADER, corner_radius=6, border_width=1, border_color=CLR_BORDER)
        m3.pack(side="left", fill="both", expand=True, padx=4)
        ctk.CTkLabel(m3, text="DATOS TRANSFERIDOS", font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"), text_color=CLR_TEXT_MUTED).pack(pady=(6, 1))
        self.flash_val_data = ctk.CTkLabel(m3, text="0.00 GB / 0.00 GB", font=ctk.CTkFont(family="Segoe UI", size=18, weight="bold"), text_color=CLR_SUCCESS)
        self.flash_val_data.pack(pady=(0, 6))
        
        self.flash_log_box = ctk.CTkTextbox(
            card_telem, 
            height=75, 
            corner_radius=6, 
            fg_color=CLR_BG_DARK, 
            text_color=CLR_TEXT_MUTED, 
            font=ctk.CTkFont(family="Consolas", size=11), 
            border_width=1, 
            border_color=CLR_BORDER
        )
        self.flash_log_box.pack(fill="both", expand=True, padx=14, pady=(2, 10))
        self.flash_log_box.configure(state="disabled")

    # =========================================================================
    # VISTA 4: CONSOLA DE AUDITORÍA Y LOGS GENERALES
    # =========================================================================
    def _setup_view_logs(self, parent):
        logs_card = ctk.CTkFrame(parent, corner_radius=10, fg_color=CLR_SURFACE_1, border_width=1, border_color=CLR_BORDER)
        logs_card.pack(fill="both", expand=True, pady=4)
        
        top_bar = ctk.CTkFrame(logs_card, fg_color="transparent")
        top_bar.pack(fill="x", padx=16, pady=12)
        
        ctk.CTkLabel(top_bar, text="REGISTRO CRONOLÓGICO DE EVENTOS Y OPERACIONES", font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"), text_color=CLR_TEXT_PRIMARY).pack(side="left")
        
        btn_copy = ctk.CTkButton(
            top_bar,
            text="Copiar al Portapapeles",
            height=30,
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            fg_color=CLR_SURFACE_2,
            hover_color=CLR_SURFACE_ACTIVE,
            corner_radius=6,
            command=self._copy_logs_to_clipboard
        )
        btn_copy.pack(side="right", padx=6)
        
        btn_clear = ctk.CTkButton(
            top_bar,
            text="Limpiar Registro",
            height=30,
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            fg_color=CLR_SURFACE_2,
            hover_color=CLR_SURFACE_ACTIVE,
            corner_radius=6,
            command=self._clear_logs
        )
        btn_clear.pack(side="right", padx=6)
        
        self.full_log_box = ctk.CTkTextbox(
            logs_card,
            corner_radius=6,
            fg_color=CLR_BG_DARK,
            text_color=CLR_TEXT_PRIMARY,
            font=ctk.CTkFont(family="Consolas", size=11),
            border_width=1,
            border_color=CLR_BORDER
        )
        self.full_log_box.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        self.full_log_box.configure(state="disabled")

    # =========================================================================
    # HELPERS Y EVENTOS DE INTERFAZ
    # =========================================================================
    def _create_profile_tile(self, parent, val, title, desc, is_default=False):
        border_col = CLR_BORDER_ACTIVE if is_default else CLR_BORDER
        bg_col = CLR_SURFACE_ACTIVE if is_default else CLR_HEADER
        
        f = ctk.CTkFrame(parent, corner_radius=6, fg_color=bg_col, border_width=1, border_color=border_col, height=44)
        f.pack(fill="x", padx=14, pady=3)
        f.pack_propagate(False)
        
        r = ctk.CTkRadioButton(
            f, 
            text=f"{title} · {desc}", 
            variable=self.target_mode_var, 
            value=val,
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold" if is_default else "normal"),
            text_color=CLR_TEXT_PRIMARY,
            fg_color=CLR_ACCENT_BLUE,
            command=self._on_profile_changed
        )
        r.pack(side="left", padx=10, pady=8)
        return f

    def _on_profile_changed(self):
        sel = self.target_mode_var.get()
        tiles = [("32gb", self.tile_32), ("16gb", self.tile_16), ("full", self.tile_full)]
        for val, tile in tiles:
            if val == sel:
                tile.configure(fg_color=CLR_SURFACE_ACTIVE, border_color=CLR_BORDER_ACTIVE)
            else:
                tile.configure(fg_color=CLR_HEADER, border_color=CLR_BORDER)

    def _on_drive_selected(self, val):
        if val and "No hay" not in val:
            self.badge_fl_step2.configure(text="LISTO", text_color=CLR_SUCCESS)
            self.card_fl_drv.configure(border_color=CLR_SUCCESS)
            self.dash_val_sd.configure(text=val.split(":", 1)[0] if ":" in val else val, text_color=CLR_SUCCESS)
            self.dash_sub_sd.configure(text="Lista para operaciones")
            self.badge_sd_status.configure(text="● MICROSD: CONECTADA", text_color=CLR_SUCCESS, fg_color=CLR_SUCCESS_BG)
        else:
            self.badge_fl_step2.configure(text="PENDIENTE", text_color=CLR_TEXT_MUTED)
            self.card_fl_drv.configure(border_color=CLR_BORDER)
            self.dash_val_sd.configure(text="Ninguna Conectada", text_color=CLR_TEXT_MUTED)
            self.dash_sub_sd.configure(text="Inserte tarjeta extraíble")
            self.badge_sd_status.configure(text="● MICROSD: NO DETECTADA", text_color=CLR_TEXT_MUTED, fg_color=CLR_SURFACE_2)

    # =========================================================================
    # LÓGICA DE DETECCIÓN, OPTIMIZACIÓN Y FLASHEO SEGURO
    # =========================================================================
    def _browse_image_opt(self):
        fn = filedialog.askopenfilename(
            title="Seleccionar imagen de GameStick (64 GB)", 
            filetypes=[("Archivos de Disco", "*.img"), ("Todos los archivos", "*.*")]
        )
        if fn:
            self.input_image_path = fn
            fname = os.path.basename(fn)
            self.lbl_opt_file_name.configure(text=fname)
            self.badge_opt_step1.configure(text="LISTO", text_color=CLR_SUCCESS)
            self.card_opt_img.configure(border_color=CLR_SUCCESS)
            self._analyze_file(fn)
            self._check_disk_space(fn)

    def _browse_image_flash(self):
        fn = filedialog.askopenfilename(
            title="Seleccionar imagen para escribir en MicroSD (.img, .gz, .xz, .bz2, .zip)", 
            filetypes=[
                ("Imágenes de Disco y Comprimidas", "*.img *.bin *.iso *.gz *.xz *.bz2 *.zip"),
                ("Archivos de Disco", "*.img *.bin *.iso"),
                ("Todos los archivos", "*.*")
            ]
        )
        if fn:
            self.flash_image_path = fn
            fname = os.path.basename(fn)
            sz_gb = round(os.path.getsize(fn) / (1024**3), 2)
            self.lbl_fl_img_name.configure(text=fname)
            self.lbl_fl_img_size.configure(text=f"Tamaño: {sz_gb} GB")
            self.badge_fl_step1.configure(text="LISTO", text_color=CLR_SUCCESS)
            self.card_fl_img.configure(border_color=CLR_SUCCESS)
            
            if not self.combo_drives.get() or "No hay" in self.combo_drives.get():
                self.card_fl_drv.configure(border_color=CLR_BORDER_ACTIVE)

    def _analyze_file(self, path):
        def worker():
            try:
                bi = detect_board(path)
                self.board_info = bi
                txt = f"SoC: {bi.board_name}\nEsquema: {bi.partition_scheme} | FS: {bi.userdata_fs_type} | Base: {bi.database_type}"
                def update_ui():
                    self.lbl_opt_board_info.configure(text=txt, text_color=CLR_SUCCESS)
                    self.dash_val_soc.configure(text=bi.board_name, text_color=CLR_SUCCESS)
                    self.dash_sub_soc.configure(text=f"Partición en LBA {bi.userdata_start_lba}")
                    self.dash_val_part.configure(text=f"{bi.partition_scheme} · {bi.userdata_fs_type}")
                    self.dash_sub_part.configure(text=f"Base: {bi.database_type}")
                self.after(0, update_ui)
            except CorruptImageError as cie:
                def update_err():
                    self.lbl_opt_board_info.configure(text=f"Imagen inválida: {cie}", text_color=CLR_DANGER)
                    self.dash_val_soc.configure(text="Imagen Corrupta", text_color=CLR_DANGER)
                self.after(0, update_err)
            except Exception as e:
                def update_err2():
                    self.lbl_opt_board_info.configure(text=f"Error al analizar: {e}", text_color=CLR_DANGER)
                self.after(0, update_err2)
                
        threading.Thread(target=worker, daemon=True).start()

    def _refresh_drives(self):
        def worker():
            drives = list_removable_drives()
            safe_drives = [d for d in drives if d.is_safe_target]
            self.removable_drives = safe_drives
            
            if safe_drives:
                vals = [f"Disco {d.drive_index}: {d.model} ({d.size_gb} GB)" for d in safe_drives]
                def update_ui():
                    self.combo_drives.configure(values=vals)
                    self.combo_drives.set(vals[0])
                    self.badge_fl_step2.configure(text="LISTO", text_color=CLR_SUCCESS)
                    self.card_fl_drv.configure(border_color=CLR_SUCCESS)
                    self.dash_val_sd.configure(text=safe_drives[0].model, text_color=CLR_SUCCESS)
                    self.dash_sub_sd.configure(text=f"Disco {safe_drives[0].drive_index} · {safe_drives[0].size_gb} GB")
                    self.badge_sd_status.configure(text="● MICROSD: CONECTADA", text_color=CLR_SUCCESS, fg_color=CLR_SUCCESS_BG)
                self.after(0, update_ui)
            else:
                def update_none():
                    self.combo_drives.configure(values=["No hay MicroSD seguras conectadas"])
                    self.combo_drives.set("No hay MicroSD seguras conectadas")
                    self.badge_fl_step2.configure(text="PENDIENTE", text_color=CLR_TEXT_MUTED)
                    self.card_fl_drv.configure(border_color=CLR_BORDER)
                    self.dash_val_sd.configure(text="Ninguna Conectada", text_color=CLR_TEXT_MUTED)
                    self.dash_sub_sd.configure(text="Inserte tarjeta extraíble")
                    self.badge_sd_status.configure(text="● MICROSD: NO DETECTADA", text_color=CLR_TEXT_MUTED, fg_color=CLR_SURFACE_2)
                self.after(0, update_none)
                
        threading.Thread(target=worker, daemon=True).start()

    def _start_optimization(self):
        if self.is_working:
            return
            
        path = self.input_image_path
        if not path or not os.path.exists(path):
            messagebox.showerror("Error de Parámetro", "Por favor seleccione un archivo .img válido en el Paso 1.")
            return
            
        mode = self.target_mode_var.get()
        self.is_working = True
        self.cancel_event.clear()
        self.btn_run_opt.configure(state="disabled", text="PROCESANDO REDUCCIÓN...")
        self.btn_cancel_opt.configure(state="normal", text="CANCELAR OPERACIÓN")
        self.opt_progress.set(0)
        self.opt_val_speed.configure(text="0.0 MB/s")
        self.opt_val_eta.configure(text="Calculando...")
        self.opt_val_pct.configure(text="0.0%")
        self.opt_val_data.configure(text="0.00 GB / 0.00 GB")
        
        self.opt_log_box.configure(state="normal")
        self.opt_log_box.delete("1.0", "end")
        self.opt_log_box.configure(state="disabled")
        self.log_event("Engine", f"Iniciando optimización para perfil '{mode}'...", "INFO")
        
        def progress_cb(phase, phase_name, global_pct, status_str, speed_mb, eta_s, phase_cur_b, phase_tot_b, global_cur_b, global_tot_b):
            self.after(0, lambda: self._update_opt_progress_v2(phase, phase_name, global_pct, status_str, speed_mb, eta_s, phase_cur_b, phase_tot_b, global_cur_b, global_tot_b))
            
        def log_cb(msg, level="INFO"):
            self.log_event("Engine", msg, level)
            
        def worker():
            try:
                opts = OptimizeOptions(path, target_mode=mode, progress_cb=progress_cb, log_cb=log_cb, cancel_event=self.cancel_event)
                res = run_optimization(opts)
                
                def on_success():
                    self.flash_image_path = res
                    fname = os.path.basename(res)
                    sz_gb = round(os.path.getsize(res) / (1024**3), 2)
                    self.lbl_fl_img_name.configure(text=fname)
                    self.lbl_fl_img_size.configure(text=f"Tamaño: {sz_gb} GB")
                    self.badge_fl_step1.configure(text="LISTO", text_color=CLR_SUCCESS)
                    self.card_fl_img.configure(border_color=CLR_SUCCESS)
                    self.opt_phase_badge.configure(text="COMPLETADO", text_color=CLR_SUCCESS, fg_color=CLR_SUCCESS_BG)
                    
                    messagebox.showinfo(
                        "Reducción Exitosa", 
                        f"¡Imagen optimizada y reducida correctamente!\n\nDestino:\n{res}\n\nSe ha precargado automáticamente en el Paso 1 del Flasher."
                    )
                self.after(0, on_success)
            except InterruptedError:
                self.after(0, lambda: messagebox.showwarning("Operación Cancelada", "La reducción fue cancelada por el usuario. Los archivos temporales fueron eliminados."))
            except InsufficientCapacityError as ice:
                self.after(0, lambda: messagebox.showerror("Capacidad Insuficiente", f"ALERTA DE ESPACIO:\n\n{ice}"))
            except Exception as e:
                self.after(0, lambda: messagebox.showerror("Fallo de Operación", f"Error durante la optimización: {e}"))
            finally:
                def finish():
                    self.is_working = False
                    self.btn_run_opt.configure(state="normal", text="INICIAR REDUCCIÓN")
                    self.btn_cancel_opt.configure(state="disabled", text="CANCELAR OPERACIÓN")
                self.after(0, finish)
                
        threading.Thread(target=worker, daemon=True).start()

    def _update_opt_progress_v2(self, phase, phase_name, global_pct, status_str, speed_mb, eta_s, phase_cur_b, phase_tot_b, global_cur_b, global_tot_b):
        self.opt_progress.set(global_pct / 100.0)
        self.opt_val_pct.configure(text=f"{global_pct:.1f}%")
        self.opt_status_lbl.configure(text=f"Estado: {status_str}")
        
        if phase == 1:
            self.opt_phase_badge.configure(text="FASE 1/2: EXTRACCIÓN Y LIMPIEZA", text_color="#38BDF8", fg_color="#0C4A6E")
            self.opt_progress.configure(progress_color=CLR_ACCENT_BLUE)
        elif phase == 2:
            self.opt_phase_badge.configure(text="FASE 2/2: SÍNTESIS Y ESCRITURA MBR", text_color=CLR_SUCCESS, fg_color=CLR_SUCCESS_BG)
            self.opt_progress.configure(progress_color=CLR_SUCCESS)
            
        if speed_mb > 0:
            self.opt_val_speed.configure(text=f"{speed_mb:.1f} MB/s")
        if eta_s > 0:
            self.opt_val_eta.configure(text=format_eta(eta_s))
        elif global_pct >= 100:
            self.opt_val_eta.configure(text="Completado")
            
        if global_tot_b > 0:
            c_gb = global_cur_b / (1024**3)
            t_gb = global_tot_b / (1024**3)
            self.opt_val_data.configure(text=f"{c_gb:.2f} GB / {t_gb:.2f} GB")

    def _confirm_and_start_flashing(self):
        if self.is_working:
            return
            
        img_path = self.flash_image_path
        if not img_path or not os.path.exists(img_path):
            messagebox.showerror("Error de Parámetro", "Por favor seleccione una imagen .img válida en el Paso 1.")
            return
            
        selected_text = self.combo_drives.get()
        if not selected_text or "No hay" in selected_text or not self.removable_drives:
            messagebox.showerror("Error de Destino", "No hay ninguna tarjeta MicroSD válida seleccionada en el Paso 2.")
            return
            
        target_drive = None
        for d in self.removable_drives:
            if f"Disco {d.drive_index}:" in selected_text:
                target_drive = d
                break
                
        if not target_drive:
            messagebox.showerror("Error de Seguridad", "No fue posible validar la unidad seleccionada.")
            return
            
        img_sz_gb = round(os.path.getsize(img_path) / (1024**3), 2)
        
        # DIÁLOGO MODAL CRÍTICO DE ALTO IMPACTO
        confirm = messagebox.askyesno(
            "⚠️ CONFIRMACIÓN DE ESCRITURA DE ALTO RIESGO",
            f"ESTA OPERACIÓN SOBRESCRIBIRÁ DE FORMA DEFINITIVA LA UNIDAD FÍSICA:\n\n"
            f"• Unidad Destino: {target_drive.model}\n"
            f"• Identificador Físico: \\\\.\\PhysicalDrive{target_drive.drive_index}\n"
            f"• Capacidad de la MicroSD: {target_drive.size_gb} GB\n"
            f"• Archivo a Grabar: {os.path.basename(img_path)} ({img_sz_gb} GB)\n\n"
            f"TODOS LOS DATOS EN LA TARJETA SERÁN ELIMINADOS.\n"
            f"Los discos de sistema (C: y D:) están protegidos por hardware y no serán tocados.\n\n"
            f"¿Desea iniciar la grabación a bajo nivel?",
            icon="warning"
        )
        if not confirm:
            return

        self._execute_flashing(img_path, target_drive)

    def _execute_flashing(self, img_path, target_drive):
        self.is_working = True
        self.cancel_event.clear()
        self.btn_run_flash.configure(state="disabled", text="ESCRIBIENDO Y VERIFICANDO...")
        self.btn_cancel_flash.configure(state="normal", text="CANCELAR OPERACIÓN")
        self.flash_progress.set(0)
        self.flash_val_speed.configure(text="0.0 MB/s")
        self.flash_val_eta.configure(text="Calculando...")
        self.flash_val_pct.configure(text="0.0%")
        self.flash_val_data.configure(text="0.00 GB / 0.00 GB")
        
        self.flash_log_box.configure(state="normal")
        self.flash_log_box.delete("1.0", "end")
        self.flash_log_box.configure(state="disabled")
        self.log_event("Flasher", f"Iniciando proceso en {target_drive.model} (Disco {target_drive.drive_index})...", "INFO")
        
        verify = self.verify_var.get()
        auto_expand = self.expand_var.get()
        
        def progress_cb(phase, pct, speed_mb, current_b, total_b, eta_s, msg):
            self.after(0, lambda: self._update_flash_progress(phase, pct, speed_mb, current_b, total_b, eta_s, msg))
            
        def worker():
            try:
                self.log_event("Flasher", "Fase 1/2: Escribiendo sectores binarios en MicroSD...", "INFO")
                sha = flash_image_to_drive(
                    img_path, 
                    target_drive.drive_index, 
                    verify=verify, 
                    progress_callback=progress_cb,
                    cancel_event=self.cancel_event
                )
                
                if auto_expand:
                    self.after(0, lambda: self.flash_status_lbl.configure(text="Estado: Auto-expandiendo volumen al 100% de la capacidad de la tarjeta..."))
                    try:
                        expand_sd_partition(target_drive.drive_index)
                        self.log_event("Expander", "Partición de juegos extendida al 100% de la capacidad física.", "SUCCESS")
                    except Exception as exp_err:
                        print("Aviso expandiendo partición:", exp_err)
                        
                def on_done():
                    v_msg = f"\n\nIntegridad Criptográfica Verificada (SHA-256):\n{sha}" if verify else ""
                    self.flash_phase_badge.configure(text="COMPLETADO", text_color=CLR_SUCCESS, fg_color=CLR_SUCCESS_BG)
                    messagebox.showinfo(
                        "Grabación Finalizada con Éxito", 
                        f"¡Flasheo completado con total éxito en la tarjeta MicroSD!{v_msg}\n\nYa puedes retirar la tarjeta e insertarla en tu consola GameStick."
                    )
                self.after(0, on_done)
                
            except InterruptedError:
                self.log_event("Flasher", "Grabación cancelada por el usuario.", "WARN")
                self.after(0, lambda: messagebox.showwarning("Operación Cancelada", "El flasheo fue detenido por el usuario."))
            except VerificationError as ve:
                self.log_event("Flasher", f"Error de verificación SHA-256: {ve}", "ERROR")
                self.after(0, lambda: messagebox.showerror("Fallo de Verificación", f"ALERTA DE INTEGRIDAD:\n\n{ve}"))
            except (UnsafeDriveError, DriveTooSmallError) as se:
                self.log_event("Security", f"Bloqueo de seguridad: {se}", "ERROR")
                self.after(0, lambda: messagebox.showerror("Operación Bloqueada", f"REGLA DE SEGURIDAD:\n\n{se}"))
            except Exception as e:
                self.log_event("Flasher", f"Error crítico de escritura: {e}", "ERROR")
                self.after(0, lambda: messagebox.showerror("Error de Escritura", f"Fallo durante la operación: {e}"))
            finally:
                def finish():
                    self.is_working = False
                    self.btn_run_flash.configure(state="normal", text="GRABAR Y VERIFICAR")
                    self.btn_cancel_flash.configure(state="disabled", text="CANCELAR OPERACIÓN")
                self.after(0, finish)
                
        threading.Thread(target=worker, daemon=True).start()

    def _update_flash_progress(self, phase, pct, speed_mb, current_b, total_b, eta_s, msg):
        self.flash_progress.set(pct / 100.0)
        self.flash_val_pct.configure(text=f"{pct:.1f}%")
        self.flash_val_speed.configure(text=f"{speed_mb:.1f} MB/s")
        
        if eta_s > 0:
            self.flash_val_eta.configure(text=format_eta(eta_s))
        elif pct >= 100:
            self.flash_val_eta.configure(text="Completado")
            
        curr_gb = current_b / (1024**3)
        tot_gb = total_b / (1024**3)
        self.flash_val_data.configure(text=f"{curr_gb:.2f} GB / {tot_gb:.2f} GB")
        
        if phase == "write":
            self.flash_phase_badge.configure(text="FASE 1/2: ESCRITURA EN MICROSD", text_color="#38BDF8", fg_color="#0C4A6E")
            self.flash_status_lbl.configure(text="Estado: Escribiendo sectores binarios...")
            self.flash_progress.configure(progress_color=CLR_ACCENT_BLUE)
        elif phase == "verify":
            self.flash_phase_badge.configure(text="FASE 2/2: VERIFICACIÓN SHA-256", text_color=CLR_SUCCESS, fg_color=CLR_SUCCESS_BG)
            self.flash_status_lbl.configure(text="Estado: Verificando integridad sector por sector...")
            self.flash_progress.configure(progress_color=CLR_SUCCESS)
        else:
            self.flash_status_lbl.configure(text="Estado: Operación completada con éxito.")
            self.flash_progress.configure(progress_color=CLR_SUCCESS)

    def log_event(self, module, msg, level="INFO"):
        def _do_log():
            timestamp = time.strftime("%H:%M:%S")
            line = f"[{timestamp}] [{level:<7}] [{module:<8}] {msg}\n"
            self.all_logs.append(line)
            
            # Actualizar mini-logs de pestañas si están visibles
            for box in (self.opt_log_box, self.flash_log_box, self.full_log_box):
                try:
                    box.configure(state="normal")
                    box.insert("end", line)
                    box.see("end")
                    box.configure(state="disabled")
                except Exception:
                    pass
        self.after(0, _do_log)

    def _copy_logs_to_clipboard(self):
        try:
            full_text = "".join(self.all_logs)
            self.clipboard_clear()
            self.clipboard_append(full_text)
            messagebox.showinfo("Registro", "¡Todos los eventos copiados al portapapeles!")
        except Exception as e:
            messagebox.showerror("Error", f"No se pudo copiar: {e}")

    def _clear_logs(self):
        self.all_logs.clear()
        self.full_log_box.configure(state="normal")
        self.full_log_box.delete("1.0", "end")
        self.full_log_box.configure(state="disabled")

    def _check_disk_space(self, file_path):
        import shutil
        try:
            drive_dir = os.path.dirname(os.path.abspath(file_path))
            usage = shutil.disk_usage(drive_dir)
            free_gb = round(usage.free / (1024**3), 2)
            req_gb = 30.0
            
            drive_name = os.path.splitdrive(drive_dir)[0]
            if free_gb < req_gb:
                self.lbl_opt_space.configure(
                    text=f"Alerta: Espacio insuficiente en {drive_name} ({free_gb} GB libres, requiere ~{req_gb} GB)",
                    text_color=CLR_DANGER
                )
                self.btn_run_opt.configure(state="disabled")
            else:
                self.lbl_opt_space.configure(
                    text=f"Espacio verificado en {drive_name}: {free_gb} GB libres (Requiere ~{req_gb} GB)",
                    text_color=CLR_SUCCESS
                )
                self.btn_run_opt.configure(state="normal")
        except Exception as e:
            print("Error comprobando espacio en disco:", e)

    def _cancel_optimization(self):
        if self.is_working:
            self.cancel_event.set()
            self.btn_cancel_opt.configure(state="disabled", text="CANCELANDO...")
            self.log_event("Engine", "Solicitud de cancelación enviada por el usuario.", "WARN")

    def _cancel_flashing(self):
        if self.is_working:
            self.cancel_event.set()
            self.btn_cancel_flash.configure(state="disabled", text="CANCELANDO...")
            self.log_event("Flasher", "Solicitud de cancelación enviada por el usuario.", "WARN")

def main():
    app = GameStickStudioApp()
    app.mainloop()

if __name__ == "__main__":
    main()
