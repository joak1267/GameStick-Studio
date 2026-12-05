"""
GameStick Studio - Extensible Board Profiles Loader
Carga y valida perfiles de hardware desde profiles/*.json para soportar
nuevas placas y consolas retro sin modificar el motor Python.
"""
import json
import os
from typing import Any, Dict, List

REQUIRED_KEYS = ("id", "name", "soc_family", "partition_scheme", "userdata_fs")


def load_board_profiles(profiles_dir: str = None) -> List[Dict[str, Any]]:
    if profiles_dir is None:
        profiles_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "profiles")

    if not os.path.isdir(profiles_dir):
        return []

    profiles: List[Dict[str, Any]] = []
    for filename in sorted(os.listdir(profiles_dir)):
        if not filename.lower().endswith(".json"):
            continue
        full_path = os.path.join(profiles_dir, filename)
        with open(full_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        missing = [k for k in REQUIRED_KEYS if k not in data or not data[k]]
        if missing:
            raise ValueError(f"Perfil inválido '{filename}': faltan campos requeridos {missing}")
        profiles.append(data)

    return profiles
