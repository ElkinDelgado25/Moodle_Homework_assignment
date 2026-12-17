"""Muestra el panel, el menú y los avisos del CLI con cada acento de ui.ACCENT_OPTIONS.

Sirve para comparar paletas antes de cambiar ui.ACCENT. Uso: uv run python scripts/preview_theme.py
"""

from moodle_tasks import ui


def main() -> None:
    chosen = ui.THEME
    try:
        for name, accent in ui.ACCENT_OPTIONS.items():
            # Las funciones de ui leen ui.THEME al dibujar: se cambia solo durante la vista previa.
            ui.THEME = ui.build_theme(accent)
            console = ui.themed_console()
            console.print()
            console.rule(f"[title]Acento {name} ({accent})")
            ui.show_dashboard("estudiante@uleam.edu.ec", ui.ConnectionState.CONNECTED, agent="Claude Code",
                              console=console)
            ui.show_setup_menu()
            console.print("[warning]Hay una versión nueva: 0.6.0 → 0.6.1.[/warning]")
            console.print("Estado con fallo: [error]● Con problemas[/error]")
    finally:
        ui.THEME = chosen


if __name__ == "__main__":
    main()
