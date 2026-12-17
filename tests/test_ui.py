"""Identidad visual de la terminal: un solo tema con nombres por función."""

import importlib.util
import io
import re
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from rich.console import Console

import helpers  # noqa: F401 - aísla las pruebas de la configuración real
from moodle_tasks import ui

ROOT = Path(__file__).resolve().parents[1]
# Colores escritos a mano: hexadecimales o nombres de Rich dentro de un estilo o del markup.
LOOSE_COLOR = re.compile(r"#[0-9a-fA-F]{6}\b|\[/?(?:bold |dim )?(?:red|green|yellow|cyan|magenta|blue|bright_\w+)\]"
                         r"|style=\"(?:bold )?(?:red|green|yellow|cyan|magenta|blue|dim|bright_\w+)\"")


class ThemeTests(unittest.TestCase):
    def test_colors_only_live_in_the_theme(self):
        for path in (ROOT / "src/moodle_tasks/setup.py", ROOT / "src/moodle_tasks/updates.py",
                     ROOT / "src/moodle_tasks/status.py", ROOT / "scripts/install.py"):
            with self.subTest(path=path.name):
                self.assertEqual(LOOSE_COLOR.findall(path.read_text(encoding="utf-8")), [])

    def test_the_theme_names_every_role_of_the_palette(self):
        styles = ui.THEME.styles
        for name in ("text", "strong", "muted", "border", "accent", "title", "option", "warning", "ok", "error"):
            self.assertIn(name, styles)
        self.assertEqual(styles["warning"].color.name.lower(), ui.ACCENT.lower())
        self.assertEqual(styles["border"].color.name.lower(), ui.BORDER.lower())

    def test_green_and_red_are_only_for_the_connection_states(self):
        self.assertEqual(ui.STATE_STYLES, {ui.ConnectionState.NOT_STARTED: "muted",
                                           ui.ConnectionState.CONNECTED: "ok",
                                           ui.ConnectionState.PROBLEMS: "error"})
        source = (ROOT / "src/moodle_tasks/ui.py").read_text(encoding="utf-8")
        self.assertEqual(len(re.findall(r'"ok"|"error"', source)), 4)  # el tema y STATE_STYLES

    def test_the_dashboard_uses_the_theme_on_a_console_without_it(self):
        output = io.StringIO()
        console = Console(file=output, width=100, force_terminal=True, color_system="truecolor")
        ui.show_dashboard("estudiante@uleam.edu.ec", ui.ConnectionState.CONNECTED, console=console)
        rendered = output.getvalue()
        self.assertIn("Conectado", rendered)
        self.assertIn("1;38;2;63;185;80m● Conectado", rendered)  # verde y en negrita
        self.assertIn("1;38;2;230;232;235mestudiante@uleam.edu.ec", rendered)
        self.assertIn("38;2;58;63;71", rendered)     # borde #3A3F47
        self.assertNotIn("38;2;255;101;85", rendered)  # el rojo anterior del título

    def test_the_preview_shows_every_accent_and_keeps_the_chosen_theme(self):
        spec = importlib.util.spec_from_file_location("preview_theme", ROOT / "scripts/preview_theme.py")
        preview = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(preview)
        chosen = ui.THEME
        output = io.StringIO()
        with redirect_stdout(output):
            preview.main()
        for name in ui.ACCENT_OPTIONS:
            self.assertIn(f"Acento {name}", output.getvalue())
        self.assertIs(ui.THEME, chosen)

    def test_the_logo_goes_from_light_to_medium_gray(self):
        colors = [span.style for span in ui.logo().spans]
        self.assertEqual(colors, list(ui.LOGO_GRADIENT))


if __name__ == "__main__":
    unittest.main()
