"""UI strings prepared for translation (interface is English first; pt-BR started)."""

from __future__ import annotations

import bpy

TRANSLATIONS = {
    "pt_BR": {
        ("*", "Needs Calibration"): "Precisa de calibração",
        ("*", "Analyze Rig"): "Analisar rig",
        ("*", "Inspect Rig"): "Inspecionar rig",
        ("*", "Confirm Mapping"): "Confirmar mapeamento",
        ("*", "Restore Pose"): "Restaurar pose",
        ("*", "Test Curl"): "Testar flexão",
        ("*", "Key Gesture"): "Gravar gesto",
        ("*", "Preview Gesture"): "Pré-visualizar gesto",
        ("*", "Hands"): "Mãos",
        ("*", "Timing"): "Tempo",
        ("*", "Character"): "Personagem",
        ("*", "Rig Mapping"): "Mapeamento do rig",
        ("*", "Diagnostics"): "Diagnóstico",
        ("*", "About"): "Sobre",
    }
}


def register(package: str) -> None:
    bpy.app.translations.register(package, TRANSLATIONS)


def unregister(package: str) -> None:
    try:
        bpy.app.translations.unregister(package)
    except (ValueError, RuntimeError):
        pass
