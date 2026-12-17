"""Identidad visual de la terminal; no se imprime en el transporte MCP.

Todos los colores del CLI salen de THEME, con nombres por función: el resto del código escribe
[warning]…[/warning] o style="muted", nunca un color suelto. Paleta minimalista: texto blanco suave,
gris para lo secundario, bordes discretos y un solo acento azul. Verde y rojo quedan para los estados
«Conectado» y «Con problemas» (y para un fallo que impide continuar).
"""

from enum import Enum

from rich.console import Console, Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich.theme import Theme

from .agents import AgentDetection
from .system import describe_system


class ConnectionState(Enum):
    NOT_STARTED = "Sin iniciar"
    CONNECTED = "Conectado"
    PROBLEMS = "Con problemas"


TEXT = "#E6E8EB"
MUTED = "#8B9099"
BORDER = "#3A3F47"
# Acentos que se compararon con scripts/preview_theme.py; se eligió el azul.
ACCENT_OPTIONS = {"azul": "#5B9CF5", "verde menta": "#4FD1A5", "violeta": "#A78BFA"}
ACCENT = ACCENT_OPTIONS["azul"]
OK = "#3FB950"
ERROR = "#F85149"
# El logo, de gris claro a gris medio; el acento queda para el título del panel.
LOGO_GRADIENT = ("#F2F3F5", "#D5D8DD", "#B8BCC4", "#9BA0A9", "#7E848E")


def build_theme(accent: str = ACCENT) -> Theme:
    """Tema del CLI con un acento. Un estilo compuesto («bold ok») no se resuelve con nombres del tema: cada
    nombre ya trae su negrita."""
    return Theme({
        "text": TEXT,
        "strong": f"bold {TEXT}",
        "muted": MUTED,
        "border": BORDER,
        "accent": accent,
        "title": f"bold {accent}",
        "option": f"bold {accent}",
        "warning": accent,
        "ok": f"bold {OK}",
        "error": f"bold {ERROR}",
        # Estilos propios de Rich que también usa el CLI.
        "rule.line": BORDER,
        "rule.text": f"bold {accent}",
        "status.spinner": accent,
        "prompt.choices": f"bold {accent}",
    })


THEME = build_theme()
STATE_STYLES = {ConnectionState.NOT_STARTED: "muted", ConnectionState.CONNECTED: "ok",
                ConnectionState.PROBLEMS: "error"}

GLYPHS = {
    "M": ("#   #", "## ##", "# # #", "#   #", "#   #"),
    "O": (" ### ", "#   #", "#   #", "#   #", " ### "),
    "D": ("#### ", "#   #", "#   #", "#   #", "#### "),
    "L": ("#    ", "#    ", "#    ", "#    ", "#####"),
    "E": ("#####", "#    ", "#### ", "#    ", "#####"),
}


def themed_console(**options) -> Console:
    """Consola con el tema de Moodle MCP."""
    return Console(theme=THEME, **options)


def clean_display(value: str) -> str:
    return "".join(character for character in value if character.isprintable())


def logo() -> Text:
    text = Text()
    for row, color in enumerate(LOGO_GRADIENT):
        pixels = " ".join(GLYPHS[letter][row] for letter in "MOODLE").replace("#", "█")
        text.append(pixels, style=color)
        if row < len(LOGO_GRADIENT) - 1:
            text.append("\n")
    return text


def show_dashboard(
    username: str | None = None,
    state: ConnectionState = ConnectionState.NOT_STARTED,
    *,
    agent: str | None = None,
    detail: str | None = None,
    console: Console | None = None,
    refresh: bool = False,
) -> None:
    console = console or themed_console()
    if refresh and console.is_terminal and not console.is_dumb_terminal:
        console.clear()
    account = Text()
    account.append("Cuenta\n", style="muted")
    account.append(clean_display(username) if username else "Sin cuenta configurada", style="strong")
    account.append("\n\nEstado: ", style="text")
    account.append("● " + state.value, style=STATE_STYLES[state])
    if agent:
        account.append("\nAgente: " + clean_display(agent), style="muted")
    account.append("\nSistema: " + clean_display(describe_system()), style="muted")
    width = min(console.width, 100)
    mark = logo() if width >= 43 else Text("MOODLE", style="title")
    if width >= 78:
        body = Table.grid(padding=(0, 3))
        body.add_column(width=35, no_wrap=True)
        body.add_column(ratio=1)
        body.add_row(mark, account)
    else:
        body = Group(mark, Text(""), account)
    if detail:
        body = Group(body, Text(""), Text(clean_display(detail), style="muted"))
    # Una consola ajena (p. ej. la de una prueba) también entiende los nombres del tema.
    with console.use_theme(THEME):
        console.print(Panel(body, title=Text("MCP · Aula Moodle", style="title"), border_style="border",
                            padding=(1, 2), width=width))


def show_agent_menu(agents: dict[str, str], detected: dict[str, AgentDetection] | None = None, *, title: str = "¿En cuál agente quieres usar Moodle?") -> None:
    options = Text()
    for index, (agent, label) in enumerate(agents.items(), 1):
        options.append(f"  {index}  ", style="option")
        options.append(label, style="text")
        if detected:
            status = detected[agent]
            options.append(" · " + status.availability, style="muted")
            if status.moodle_configured:
                options.append(" · Moodle configurado", style="accent")
        options.append("\n")
    console = themed_console()
    console.print(Panel(options, title=Text(title, style="title"), border_style="border", width=min(console.width, 100)))


def show_setup_menu() -> None:
    options = Text()
    # «Salir» va al final, como en cualquier menú: así no se elige por error en lugar de otra opción.
    for index, label in enumerate(("Cambiar credenciales", "Configurar otro agente", "Validar cuenta", "Salir"), 1):
        options.append(f"  {index}  ", style="option")
        options.append(label + "\n", style="text")
    console = themed_console()
    console.print(Panel(options, title=Text("¿Qué quieres hacer?", style="title"), border_style="border",
                        width=min(console.width, 100)))
