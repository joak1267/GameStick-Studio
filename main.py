"""
GameStick Studio - Lanzador Principal
Inicia la interfaz gráfica de usuario.
"""
import sys, os

# Añadir base_dir al PATH
base_dir = os.path.dirname(os.path.abspath(__file__))
if base_dir not in sys.path:
    sys.path.insert(0, base_dir)

from gui.app import main

if __name__ == "__main__":
    main()
