import ast
import subprocess
import sys
import unittest
from pathlib import Path

import helpers  # noqa: F401 - aísla las pruebas de la configuración real

PACKAGE = Path(__file__).resolve().parents[1] / "src" / "moodle_tasks"


def local_imports(module: str) -> set[str]:
    """Módulos del paquete que importa module, también dentro de funciones."""
    tree = ast.parse((PACKAGE / f"{module}.py").read_text(encoding="utf-8"))
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 1:
            found.update([node.module] if node.module else [alias.name for alias in node.names])
    return found


class ArchitectureTests(unittest.TestCase):
    def test_the_core_only_depends_on_errors(self):
        self.assertLessEqual(local_imports("core"), {"errors"})

    def test_the_login_only_depends_on_the_core_and_the_configuration(self):
        self.assertLessEqual(local_imports("auth"), {"config", "core", "errors"})

    def test_the_configuration_only_depends_on_storage(self):
        self.assertLessEqual(local_imports("config"), {"storage"})

    def test_only_the_entry_points_import_the_terminal_command(self):
        # El servidor MCP la usa desde su módulo de tareas.
        importers = sorted(path.stem for path in PACKAGE.glob("*.py") if "main" in local_imports(path.stem))
        self.assertEqual(importers, ["cli", "server_assignments"])

    def test_each_tool_module_only_builds_on_the_common_base(self):
        # Los temas no se importan entre sí: server.py es el único que los junta.
        themes = {"server_assignments", "server_materials", "server_course", "server_documents"}
        for module in themes:
            with self.subTest(module=module):
                self.assertFalse(local_imports(module) & (themes | {"server"}))
        self.assertFalse(local_imports("server_base") & (themes | {"server"}))

    def test_the_terminal_command_imports_each_tool_only_when_it_runs(self):
        code = ("import sys\n"
                "import moodle_tasks.cli\n"
                "print(sorted(name for name in ('moodle_tasks.server', 'mcp', 'docx', 'fpdf', 'pypdf')"
                " if name in sys.modules))")
        output = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
        self.assertEqual(output.strip(), "[]")

    def test_the_terminal_command_reads_the_configuration_without_playwright(self):
        # Playwright cuesta ~110 ms de importación; --help y la lectura de credentials.env no lo necesitan.
        code = ("import sys\n"
                "import moodle_tasks.cli\n"
                "moodle_tasks.cli.config_values()\n"
                "print('playwright' in sys.modules)")
        output = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
        self.assertEqual(output.strip(), "False")

    def test_the_mcp_server_starts_without_the_document_builders(self):
        # pypdf, python-docx y fpdf2 suman ~200 ms: se cargan al generar o verificar un entregable.
        code = ("import sys\n"
                "from moodle_tasks.server import create_server\n"
                "create_server()\n"
                "print(sorted(name for name in ('docx', 'fpdf', 'pypdf') if name in sys.modules))")
        output = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
        self.assertEqual(output.strip().splitlines()[-1], "[]")

    def test_the_local_server_does_not_load_the_remote_mode(self):
        # El modo remoto (OAuth, SQLite, cifrado) solo se importa con serve --http.
        code = ("import sys\n"
                "from moodle_tasks.server import create_server\n"
                "create_server()\n"
                "print(sorted(name for name in ('moodle_tasks.remote', 'moodle_tasks.remote_store', 'moodle_tasks.remote_auth')"
                " if name in sys.modules))")
        output = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
        self.assertEqual(output.strip().splitlines()[-1], "[]")

    def test_the_remote_store_and_pages_are_independent_of_the_browser_and_the_server(self):
        for module in ("remote_store", "remote_pages"):
            with self.subTest(module=module):
                self.assertEqual(local_imports(module), set())
        self.assertLessEqual(local_imports("remote_auth"), {"errors", "remote_pages", "remote_store"})

    def test_the_terminal_query_does_not_load_the_mcp_server_or_the_document_builders(self):
        # print_tasks con una tarea pendiente es lo que antes cargaba todo el servidor para pending_table.
        code = ("import contextlib, io, sys\n"
                "from moodle_tasks.core import Assignment\n"
                "from moodle_tasks.main import print_tasks\n"
                "import moodle_tasks.assignment\n"
                "with contextlib.redirect_stdout(io.StringIO()):\n"
                "    print_tasks([Assignment('T', 'https://moodle.test/mod/assign/view.php?id=1', '', '', '', False)])\n"
                "print(sorted(name for name in ('moodle_tasks.server', 'mcp', 'docx', 'fpdf') if name in sys.modules))")
        output = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
        self.assertEqual(output.strip().splitlines()[-1], "[]")


if __name__ == "__main__":
    unittest.main()
