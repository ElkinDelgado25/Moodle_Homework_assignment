import asyncio
import json
import os
import re
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

from pydantic import ValidationError
from pypdf import PdfReader

import helpers  # noqa: F401 - aísla las pruebas de la configuración real
from moodle_tasks.document import (
    MissingCoverFields,
    build_delivery,
    build_docx,
    cover_values,
    export_pdf,
    export_with_libreoffice,
    find_soffice,
    safe_file_name,
)
from moodle_tasks.document_model import CoverFields, DeliveryDocument, parse_inline
from moodle_tasks.verification import check_delivery_pair, inspect_docx

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
from moodle_tasks.document import TEMPLATE  # noqa: E402 - el asset del paquete instalado

COVER = CoverFields(materia="Desarrollo Móvil", nombre_docente="Ing. Ana & <Asoc>", carrera="Software",
                    curso="Quinto \"A\"", anio=2026)
PROFILE = {"student_1": "Carlos Mendoza"}


def make_png(path: Path, size=(40, 20)) -> Path:
    from PIL import Image
    Image.new("RGB", size, (200, 30, 30)).save(path, "PNG")
    return path


def sample(**overrides) -> DeliveryDocument:
    data = {
        "title": "Informe de la práctica 3",
        "blocks": [
            {"type": "heading", "level": 1, "text": "Introducción"},
            {"type": "paragraph", "text": "Texto con **negrita**, *cursiva* y https://github.com/usuario/proyecto.\n\nSegundo párrafo."},
            {"type": "numbered", "items": ["Uno", "Dos"]},
            {"type": "numbered", "items": ["Otra lista"]},
            {"type": "table", "title": "Resultados", "rows": [["Prueba", "Estado"], ["A", "OK"]]},
        ],
        "references": ["Zeta, A. (2020). *Libro*.", "Alfa, B. (2021). *Otro*. https://doi.org/10.1000/x"],
    }
    data.update(overrides)
    return DeliveryDocument.model_validate(data)


def document_xml(path: Path) -> ET.Element:
    with zipfile.ZipFile(path) as archive:
        return ET.fromstring(archive.read("word/document.xml"))


def all_text(path: Path) -> str:
    with zipfile.ZipFile(path) as archive:
        parts = [name for name in archive.namelist() if re.fullmatch(r"word/(document|header\d+)\.xml", name)]
        return "\n".join("".join(node.text or "" for node in ET.fromstring(archive.read(name)).iter(W + "t")) for name in parts)


class TemplateTests(unittest.TestCase):
    def test_docx_template_and_pdf_cover_use_the_same_lines(self):
        import importlib.util

        from docx import Document

        from moodle_tasks import document_model, pdf_render

        script = Path(__file__).resolve().parents[1] / "scripts" / "build_document_template.py"
        spec = importlib.util.spec_from_file_location("build_document_template", script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertIs(module.COVER_LINES, document_model.COVER_LINES)
        self.assertIs(pdf_render.COVER_LINES, document_model.COVER_LINES)
        expected = [(text, bold) for text, bold, _ in document_model.COVER_LINES]
        with tempfile.TemporaryDirectory() as directory:
            built = Path(directory) / "portada.docx"
            module.build_cover(built)
            for path in (built, TEMPLATE):
                with self.subTest(template=path.name):
                    cover = Document(path).paragraphs[:len(expected)]
                    self.assertEqual([(item.text, bool(item.runs and item.runs[0].bold)) for item in cover], expected)

    def test_template_has_explicit_fonts_language_and_styles(self):
        with zipfile.ZipFile(TEMPLATE) as archive:
            styles = archive.read("word/styles.xml").decode()
            settings = archive.read("word/settings.xml").decode()
            names = archive.namelist()
        self.assertNotIn("Theme=", styles)
        self.assertNotIn("cstheme", styles)
        self.assertIn('w:lang w:val="es-EC"', styles)
        self.assertIn('w:styleId="Hyperlink"', styles)
        self.assertIn('w:styleId="SourceCode"', styles)
        self.assertRegex(settings, r'compatibilityMode"[^>]*w:val="15"')
        self.assertNotIn("word/stylesWithEffects.xml", names)
        self.assertNotIn("docProps/thumbnail.jpeg", names)
        root = ET.fromstring(styles)
        for style_id in ("Normal", "Title", "Heading1", "Heading2", "Heading3", "ListBullet", "ListNumber"):
            style = root.find(f"{W}style[@{W}styleId='{style_id}']")
            fonts = style.find(f"{W}rPr/{W}rFonts")
            for attribute in ("ascii", "hAnsi", "eastAsia", "cs"):
                self.assertEqual(fonts.get(W + attribute), "Times New Roman", (style_id, attribute))
        heading3 = root.find(f"{W}style[@{W}styleId='Heading3']/{W}rPr")
        self.assertIsNotNone(heading3.find(W + "i"))

    def test_logo_is_a_floating_image_with_valid_ids(self):
        with zipfile.ZipFile(TEMPLATE) as archive:
            header = next(archive.read(name).decode() for name in archive.namelist()
                          if re.fullmatch(r"word/header\d+\.xml", name) and "graphic" in archive.read(name).decode())
        self.assertIn("<wp:anchor", header)
        self.assertNotIn("<w:tbl>", header)
        self.assertNotIn('id="0"', header)
        self.assertIn('relativeFrom="page"><wp:posOffset>914400<', header)

    def test_template_metadata_is_neutral(self):
        with zipfile.ZipFile(TEMPLATE) as archive:
            core = archive.read("docProps/core.xml").decode()
        self.assertNotIn("python-docx", core)
        self.assertNotIn("ULEAM", core)
        self.assertIn("es-EC", core)

    def test_first_page_header_does_not_end_with_a_table(self):
        with zipfile.ZipFile(TEMPLATE) as archive:
            for name in archive.namelist():
                if re.fullmatch(r"word/header\d+\.xml", name):
                    root = ET.fromstring(archive.read(name))
                    self.assertEqual(list(root)[-1].tag, W + "p", name)

    def test_cover_has_title_and_all_fields(self):
        text = all_text(TEMPLATE)
        for field in ("titulo", "materia", "nombre_docente", "estudiantes", "carrera", "curso", "anio"):
            self.assertIn("{{" + field + "}}", text)


class ModelTests(unittest.TestCase):
    def test_inline_markup(self):
        segments = parse_inline("Hola **mundo** *cursiva* [sitio](https://example.com) y https://a.test/x).")
        self.assertEqual([s["text"] for s in segments], ["Hola ", "mundo", " ", "cursiva", " ", "sitio", " y ", "https://a.test/x", ")."])
        self.assertTrue(segments[1]["bold"])
        self.assertTrue(segments[3]["italic"])
        self.assertEqual(segments[5]["link"], "https://example.com")
        self.assertEqual(segments[7]["link"], "https://a.test/x")
        self.assertEqual(parse_inline(r"precio \*no\* cursiva")[0]["text"], "precio *no* cursiva")
        self.assertEqual(parse_inline("2 * 3 * 4")[0]["text"], "2 * 3 * 4")

    def test_github_link_must_show_exact_url(self):
        with self.assertRaises(ValidationError) as caught:
            sample(blocks=[{"type": "paragraph", "text": "[mi repo](https://github.com/u/p)"}])
        self.assertIn("URL exacta", str(caught.exception))
        sample(blocks=[{"type": "paragraph", "text": "[https://github.com/u/p](https://github.com/u/p)"}])

    def test_unsafe_links_are_rejected(self):
        for text in ("[x](javascript:alert(1))", "[x](file:///etc/passwd)", "[x](https://user:pw@a.test)",
                     "[x](https://a.test/\u200bpath)", "[x](ftp://a.test)"):
            with self.assertRaises(ValidationError, msg=text):
                sample(blocks=[{"type": "paragraph", "text": text}])

    def test_block_requirements_and_limits(self):
        invalid = [
            {"type": "heading", "text": "Sin nivel"},
            {"type": "heading", "level": 4, "text": "Nivel 4"},
            {"type": "paragraph"},
            {"type": "table", "title": "T", "rows": [["a", "b"], ["c"]]},
            {"type": "table", "title": "T", "rows": [["solo encabezado"]]},
            {"type": "figure", "title": "F"},
            {"type": "bullets", "items": []},
            {"type": "desconocido", "text": "x"},
            {"type": "paragraph", "text": "x", "extra": 1},
        ]
        for block in invalid:
            with self.assertRaises(ValidationError, msg=block):
                sample(blocks=[block])
        with self.assertRaises(ValidationError):
            sample(blocks=[])
        with self.assertRaises(ValidationError):
            sample(title="   ")
        with self.assertRaises(ValidationError):
            sample(blocks=[{"type": "paragraph", "text": "x" * 20_000}] * 21)

    def test_control_characters_and_bidi_are_removed(self):
        document = sample(title="Título\x00\x0b con \u202eoculto", blocks=[{"type": "paragraph", "text": "a\x01b\x7fc"}])
        self.assertEqual(document.title, "Título con oculto")
        self.assertEqual(document.blocks[0].text, "abc")
        with self.assertRaises(ValidationError):
            sample(blocks=[{"type": "paragraph", "text": "sustituto \ud800 suelto"}])

    def test_cover_fields_normalization(self):
        cover = CoverFields(anio=2026, nombre_docente="  Ing.\n Ana  ", estudiantes=["  Ana  ", "", "Ana", " Luis\n"])
        self.assertEqual(cover.anio, "2026")
        self.assertEqual(cover.nombre_docente, "Ing. Ana")
        self.assertEqual(cover.estudiantes, ["Ana", "Luis"])
        self.assertEqual(CoverFields(estudiantes="Sola").estudiantes, ["Sola"])
        with self.assertRaises(ValidationError):
            CoverFields(anio=True)
        with self.assertRaises(ValidationError):
            CoverFields(nombre_docente="x" * 201)
        with self.assertRaises(ValidationError):
            CoverFields(estudiantes=[f"E{i}" for i in range(7)])
        with self.assertRaises(ValidationError):
            CoverFields(career="no existe")

    def test_missing_cover_fields_are_reported_and_profile_fills_student(self):
        with self.assertRaises(MissingCoverFields) as caught:
            cover_values(CoverFields(materia="Materia"), {})
        self.assertEqual(caught.exception.fields, ["nombre_docente", "estudiantes", "carrera", "curso", "anio"])
        values = cover_values(COVER, PROFILE)
        self.assertEqual(values["estudiantes"], ["Carlos Mendoza"])
        legacy = cover_values(CoverFields(), {"subject": "M", "teacher": "D", "student_1": "A", "student_2": "B",
                                              "degree": "C", "class_group": "K", "year": "2026"})
        self.assertEqual((legacy["materia"], legacy["nombre_docente"], legacy["estudiantes"], legacy["anio"]),
                         ("M", "D", ["A", "B"], "2026"))

    def test_template_tokens_cannot_be_injected(self):
        with self.assertRaises(ValidationError):
            CoverFields(nombre_docente="{{anio}}")
        with self.assertRaises(ValidationError):
            sample(title="Informe {{ nombre_docente }}")
        self.assertEqual(sample(blocks=[{"type": "code", "text": "<p>{{ nombre }}</p>"}]).blocks[0].text, "<p>{{ nombre }}</p>")

    def test_safe_file_name_drops_invisible_characters(self):
        self.assertEqual(safe_file_name("Infor\u200bme\ufeff final\u202e"), "Infor me final")

    def test_safe_file_name(self):
        self.assertEqual(safe_file_name('Informe: "final"/v2?.docx'), "Informe final v2")
        self.assertEqual(safe_file_name("CON"), "_CON")
        self.assertEqual(safe_file_name(" ... "), "Entrega")
        self.assertLessEqual(len(safe_file_name("á" * 500).encode()), 150)
        self.assertEqual(safe_file_name("Práctica Nº 3 😀"), "Práctica Nº 3 😀")


class DocxTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def build(self, content=None, cover=COVER):
        path = self.root / "entrega.docx"
        build_docx(content or sample(), cover_values(cover, PROFILE), path)
        return path

    def test_cover_is_filled_and_xml_special_characters_are_escaped(self):
        path = self.build()
        text = all_text(path)
        self.assertNotIn("{{", text)
        for value in ("Informe de la práctica 3", "Desarrollo Móvil", "Ing. Ana & <Asoc>", "Carlos Mendoza",
                      "Quinto \"A\"", "2026", "Software"):
            self.assertIn(value, text)
        self.assertEqual(inspect_docx(path)["placeholders"], [])

    def test_empty_second_student_paragraph_is_removed(self):
        path = self.build()
        paragraphs = ["".join(n.text or "" for n in p.iter(W + "t")) for p in document_xml(path).iter(W + "p")]
        index = paragraphs.index("Carlos Mendoza")
        self.assertEqual(paragraphs[index + 1], "Carrera:")
        with_partner = CoverFields(**{**COVER.model_dump(), "estudiantes": ["Carlos Mendoza", "María López"]})
        paragraphs = ["".join(n.text or "" for n in p.iter(W + "t")) for p in document_xml(self.build(cover=with_partner)).iter(W + "p")]
        self.assertEqual(paragraphs[paragraphs.index("Carlos Mendoza") + 1], "María López")

    def test_body_starts_on_page_two_with_title(self):
        root = document_xml(self.build())
        titles = [p for p in root.iter(W + "p") if p.find(f"{W}pPr/{W}pStyle") is not None
                  and p.find(f"{W}pPr/{W}pStyle").get(W + "val") == "Title"]
        self.assertEqual(len(titles), 1)
        self.assertIsNotNone(titles[0].find(f"{W}pPr/{W}pageBreakBefore"))

    def test_hyperlinks_are_external_relationships_with_style(self):
        path = self.build()
        self.assertEqual(inspect_docx(path)["hyperlinks"], ["https://doi.org/10.1000/x", "https://github.com/usuario/proyecto"])
        root = document_xml(path)
        link = root.find(f".//{W}hyperlink")
        self.assertEqual(link.find(f"{W}r/{W}rPr/{W}rStyle").get(W + "val"), "Hyperlink")

    def test_numbered_lists_restart(self):
        root = document_xml(self.build())
        ids = [p.find(f"{W}pPr/{W}numPr/{W}numId").get(W + "val") for p in root.iter(W + "p")
               if p.find(f"{W}pPr/{W}numPr/{W}numId") is not None]
        self.assertEqual(len(ids), 3)
        self.assertEqual(ids[0], ids[1])
        self.assertNotEqual(ids[1], ids[2])

    def test_references_sorted_on_new_page_with_hanging_indent(self):
        root = document_xml(self.build())
        paragraphs = list(root.iter(W + "p"))
        texts = ["".join(n.text or "" for n in p.iter(W + "t")) for p in paragraphs]
        start = texts.index("Referencias")
        self.assertIsNotNone(paragraphs[start].find(f"{W}pPr/{W}pageBreakBefore"))
        self.assertTrue(texts[start + 1].startswith("Alfa"))
        self.assertTrue(texts[start + 2].startswith("Zeta"))
        indent = paragraphs[start + 1].find(f"{W}pPr/{W}ind")
        self.assertEqual(indent.get(W + "hanging"), "720")

    def test_no_references_means_no_heading(self):
        text = all_text(self.build(sample(references=[])))
        self.assertNotIn("Referencias", text)

    def test_emoji_long_text_and_code(self):
        long_text = "palabra " * 1250
        content = sample(blocks=[{"type": "paragraph", "text": "Emoji 😀 y acentos ñ"},
                                 {"type": "paragraph", "text": long_text},
                                 {"type": "code", "text": "a = 1\n  b = 2"}])
        text = all_text(self.build(content))
        self.assertIn("😀", text)
        self.assertIn("  b = 2", text)

    def test_figures_validate_the_image(self):
        image = make_png(self.root / "captura.png")
        path = self.build(sample(blocks=[{"type": "figure", "title": "Pantalla", "path": str(image), "width_cm": 5}]))
        with zipfile.ZipFile(path) as archive:
            self.assertTrue(any(name.startswith("word/media/") for name in archive.namelist()))
            self.assertNotIn('id="0"', archive.read("word/document.xml").decode())
        fake = self.root / "falsa.png"
        fake.write_text("no soy imagen")
        with self.assertRaises(ValueError):
            self.build(sample(blocks=[{"type": "figure", "title": "F", "path": str(fake)}]))
        with self.assertRaises(ValueError):
            self.build(sample(blocks=[{"type": "figure", "title": "F", "path": "relativa.png"}]))


class PdfTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        patcher = patch("moodle_tasks.document.find_soffice", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_builtin_pdf_draws_a_figure_given_with_a_home_path(self):
        home = self.root / "home"
        home.mkdir()
        make_png(home / "captura.png")
        content = sample(blocks=[{"type": "figure", "title": "Pantalla", "path": "~/captura.png", "width_cm": 5}])
        with patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home)}):
            result = build_delivery(content, cover_values(COVER, PROFILE), self.root, "con figura")
        self.assertEqual(result["engine"], "builtin")
        self.assertEqual(result["figures"], 1)
        with zipfile.ZipFile(result["docx"]) as archive:
            self.assertTrue(any(name.startswith("word/media/") for name in archive.namelist()))
        self.assertTrue(any(len(page.images) for page in PdfReader(str(result["pdf"])).pages))

    def test_builtin_pdf_matches_the_document(self):
        result = build_delivery(sample(), cover_values(COVER, PROFILE), self.root, "Informe: práctica 3")
        self.assertEqual(result["engine"], "builtin")
        self.assertEqual(result["docx"].name, "Informe práctica 3.docx")
        self.assertEqual(result["docx"].stem, result["pdf"].stem)
        checks = check_delivery_pair(result["docx"], result["pdf"])
        self.assertTrue(checks["ok"], checks)
        self.assertGreaterEqual(checks["pages"], 3)
        self.assertIn("https://github.com/usuario/proyecto", checks["hyperlinks"])
        reader = PdfReader(str(result["pdf"]))
        self.assertEqual(reader.metadata.title, "Informe de la práctica 3")
        cover_text = reader.pages[0].extract_text()
        self.assertIn("Ing. Ana & <Asoc>", cover_text)
        self.assertNotIn("{{", "".join(page.extract_text() for page in reader.pages))
        self.assertEqual(checks["warnings"], [] if "Times" in "".join(checks["pdf_fonts"]) else checks["warnings"])

    def test_code_with_template_syntax_passes_verification(self):
        content = sample(blocks=[{"type": "code", "text": "<template>{{ titulo }}</template>"},
                                 {"type": "paragraph", "text": "Vue usa {{ variable }} en las plantillas."}])
        result = build_delivery(content, cover_values(COVER, PROFILE), self.root, "vue")
        self.assertTrue(check_delivery_pair(result["docx"], result["pdf"])["ok"])

    def test_builtin_pdf_without_any_truetype_font_falls_back(self):
        with patch("moodle_tasks.pdf_render.find_serif_fonts", return_value=("Times", None)):
            result = build_delivery(sample(blocks=[{"type": "paragraph", "text": "Emoji 😀 ñ"}]),
                                    cover_values(COVER, PROFILE), self.root, "fallback")
        self.assertTrue(result["pdf"].is_file())
        self.assertTrue(any("Times New Roman no está instalada" in warning for warning in result["warnings"]))

    def test_libreoffice_is_preferred_when_present_and_failures_fall_back(self):
        def fake_export(command, docx, outdir, timeout=120):
            raise RuntimeError("LibreOffice no generó el PDF.")

        with patch("moodle_tasks.document.find_soffice", return_value=["/usr/bin/soffice"]), \
                patch("moodle_tasks.document.export_with_libreoffice", side_effect=fake_export):
            result = build_delivery(sample(), cover_values(COVER, PROFILE), self.root, "lo")
        self.assertEqual(result["engine"], "builtin")
        self.assertTrue(any("LibreOffice falló" in warning for warning in result["warnings"]))
        with patch("moodle_tasks.document.find_soffice", return_value=None):
            with self.assertRaises(RuntimeError):
                export_pdf(sample(), cover_values(COVER, PROFILE), self.root / "x.docx", engine="libreoffice")

    def test_libreoffice_argv_keeps_the_path_as_one_argument(self):
        docx = self.root / "carpeta con espacios" / "entrega final.docx"
        docx.parent.mkdir()
        docx.write_bytes(b"PK")
        calls = []

        class FakeProcess:
            def __init__(self, argv, **kwargs):
                calls.append((argv, kwargs))
                (docx.parent / "entrega final.pdf").write_bytes(b"%PDF-1.7")

            def communicate(self, timeout=None):
                return b"", b""

        with patch("moodle_tasks.document.subprocess.Popen", FakeProcess), \
                patch("moodle_tasks.document.user_cache_dir", return_value=self.root / "cache"):
            result = export_with_libreoffice(["soffice"], docx, docx.parent)
        argv, kwargs = calls[0]
        self.assertEqual(argv[-1], str(docx))
        self.assertTrue(argv[1].startswith("-env:UserInstallation=file://"))
        self.assertIn("--headless", argv)
        self.assertEqual(kwargs["stdin"], -3)
        self.assertEqual(result, docx.parent / "entrega final.pdf")

    def test_libreoffice_timeout_and_missing_output(self):
        import subprocess

        class Hanging:
            killed = False

            def __init__(self, argv, **kwargs):
                pass

            def communicate(self, timeout=None):
                if timeout is not None and not Hanging.killed:
                    raise subprocess.TimeoutExpired("soffice", timeout)
                return b"", b""

            def kill(self):
                Hanging.killed = True

        docx = self.root / "a.docx"
        docx.write_bytes(b"PK")
        # El fake no es un proceso real: el helper que mata el grupo de procesos se prueba con uno real en
        # test_libreoffice_timeout.py, y aquí se comprueba que se usa al vencer el tiempo.
        with patch("moodle_tasks.document.subprocess.Popen", Hanging), \
                patch("moodle_tasks.document._kill_process_tree", side_effect=lambda process: process.kill()) as tree, \
                patch("moodle_tasks.document.user_cache_dir", return_value=self.root / "cache"):
            with self.assertRaises(RuntimeError):
                export_with_libreoffice(["soffice"], docx, self.root, timeout=1)
        tree.assert_called_once()
        self.assertTrue(Hanging.killed)

    def test_soffice_discovery(self):
        patch.stopall()
        with patch.dict(os.environ, {"MOODLE_SOFFICE": "/no/existe"}):
            self.assertIsNone(find_soffice())
        fake = self.root / "soffice"
        fake.write_text("")
        with patch.dict(os.environ, {"MOODLE_SOFFICE": str(fake)}):
            self.assertEqual(find_soffice(), [str(fake)])
        environment = {key: value for key, value in os.environ.items() if key != "MOODLE_SOFFICE"}
        with patch.dict(os.environ, environment, clear=True), \
                patch("moodle_tasks.document.shutil.which", side_effect=lambda name: "/bin/lowriter" if name == "lowriter" else None):
            self.assertEqual(find_soffice(), ["/bin/lowriter"])
        with patch.dict(os.environ, environment, clear=True), \
                patch("moodle_tasks.document.shutil.which", return_value=None), \
                patch("moodle_tasks.document.sys.platform", "linux"), \
                patch("moodle_tasks.document.Path.is_file", return_value=False):
            self.assertIsNone(find_soffice())

    def test_mono_font_lookup_tries_the_next_family_when_fc_match_fails(self):
        import subprocess

        from moodle_tasks import pdf_render

        font = self.root / "LiberationMono-Regular.ttf"
        font.write_bytes(b"font")
        outputs = [OSError("fc-match se colgó"), subprocess.CompletedProcess([], 0, f"Liberation Mono\t{font}", "")]
        with patch("moodle_tasks.pdf_render.sys.platform", "linux"), \
                patch("moodle_tasks.pdf_render.shutil.which", return_value="/usr/bin/fc-match"), \
                patch("moodle_tasks.pdf_render.subprocess.run", side_effect=outputs) as run:
            self.assertEqual(pdf_render.find_mono_font(), font)
        self.assertEqual([call.args[0][-1] for call in run.call_args_list],
                         ["Courier New:style=Regular", "Liberation Mono:style=Regular"])

    def test_docx_and_pdf_split_paragraphs_with_the_same_function(self):
        from moodle_tasks import document, document_model, pdf_render

        self.assertIs(document.paragraphs, document_model.paragraphs)
        self.assertIs(pdf_render.paragraphs, document_model.paragraphs)
        self.assertEqual(document_model.paragraphs("Uno\ncontinúa\n\n  \nDos  "), ["Uno continúa", "Dos"])

    def test_the_renderer_keeps_the_text_method_of_fpdf(self):
        from fpdf import FPDF

        from moodle_tasks.pdf_render import _Renderer

        self.assertIs(_Renderer.text, FPDF.text)


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.config = self.root / "config"
        self.config.mkdir()
        (self.config / "document_profile.json").write_text(json.dumps({"student_1": "Carlos Mendoza", "courses": ["Desarrollo Móvil"]}))
        for target, value in (("moodle_tasks.server_documents.user_config_dir", self.config),
                              ("moodle_tasks.paths.user_config_dir", self.config),
                              ("moodle_tasks.paths.user_cache_dir", self.root / "cache"),
                              ("moodle_tasks.delivery.user_cache_dir", self.root / "cache"),
                              ("moodle_tasks.document.find_soffice", None)):
            patcher = patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.opened = []
        patcher = patch("moodle_tasks.server_documents.open_file", side_effect=lambda path: self.opened.append(path) or True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def call(self, arguments):
        from mcp import Client

        from moodle_tasks.server import create_server

        async def run():
            async with Client(create_server()) as client:
                return await client.call_tool("build_delivery_document", arguments)
        return asyncio.run(run())

    def test_tool_builds_verifies_and_never_overwrites(self):
        destination = self.root / "Entregas"
        arguments = {"document": sample().model_dump(exclude_none=True),
                     "cover": {"materia": "Desarrollo Móvil", "nombre_docente": "Ing. Ana", "carrera": "Software",
                               "curso": "5A", "anio": "2026"},
                     "destination_directory": str(destination)}
        first = self.call(arguments)
        self.assertFalse(first.is_error, first)
        data = first.structured_content
        self.assertEqual(data["status"], "ok")
        self.assertEqual(Path(data["docx_path"]).name, "Informe de la práctica 3.docx")
        self.assertEqual(data["pdf_engine"], "builtin")
        self.assertEqual(self.opened, [Path(data["pdf_path"])])
        second = self.call(arguments).structured_content
        self.assertEqual(Path(second["docx_path"]).name, "Informe de la práctica 3 (1).docx")
        self.assertEqual(sorted(p.name for p in destination.iterdir()),
                         ["Informe de la práctica 3 (1).docx", "Informe de la práctica 3 (1).pdf",
                          "Informe de la práctica 3.docx", "Informe de la práctica 3.pdf"])
        self.assertEqual(list((self.root / "cache" / "workspaces").iterdir()), [])

    def test_missing_cover_fields_write_nothing(self):
        destination = self.root / "Entregas"
        result = self.call({"document": sample().model_dump(exclude_none=True), "cover": {"materia": "X"},
                            "destination_directory": str(destination)})
        data = result.structured_content
        self.assertEqual(data["status"], "missing_cover_fields")
        self.assertEqual(data["missing_cover_fields"], ["nombre_docente", "carrera", "curso", "anio"])
        self.assertFalse(destination.exists())

    def test_schema_rejects_unknown_fields_and_bad_destinations(self):
        cover = {"materia": "X", "nombre_docente": "Y", "carrera": "Z", "curso": "W", "anio": "2026"}
        bad = self.call({"document": {**sample().model_dump(exclude_none=True), "autor": "x"}, "cover": cover})
        self.assertTrue(bad.is_error)
        relative = self.call({"document": sample().model_dump(exclude_none=True), "cover": cover,
                              "destination_directory": "Entregas"})
        self.assertTrue(relative.is_error)
        protected = self.call({"document": sample().model_dump(exclude_none=True), "cover": cover,
                               "destination_directory": str(self.config)})
        self.assertTrue(protected.is_error)


@unittest.skipUnless(find_soffice() or os.environ.get("MOODLE_REQUIRE_SOFFICE"), "LibreOffice no está instalado")
class RealLibreOfficeTests(unittest.TestCase):
    def test_real_conversion(self):
        with tempfile.TemporaryDirectory() as directory:
            result = build_delivery(sample(), cover_values(COVER, PROFILE), Path(directory), "real", engine="libreoffice")
            checks = check_delivery_pair(result["docx"], result["pdf"])
            self.assertTrue(checks["ok"], checks)
            self.assertGreaterEqual(checks["pages"], 3)


if __name__ == "__main__":
    unittest.main()


class VerifierRegressionTests(unittest.TestCase):
    """Casos que el verificador independiente encontró fallando en la primera versión."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        patcher = patch("moodle_tasks.document.find_soffice", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def build(self, content, cover=COVER, name="x"):
        result = build_delivery(content, cover_values(cover, PROFILE), self.root, name)
        checks = check_delivery_pair(result["docx"], result["pdf"])
        self.assertTrue(checks["ok"], checks)
        return result, checks

    def test_schema_maximums_build(self):
        long_cover = CoverFields(**{**COVER.model_dump(), "estudiantes": ["A" * 200, "B" * 200]})
        result, _ = self.build(sample(title="T" * 300), cover=long_cover)
        self.assertTrue(result["pdf"].is_file())
        result, _ = self.build(sample(blocks=[{"type": "table", "title": "Larga", "rows": [["A", "B"], ["palabra " * 250, "x"]]}]))
        self.assertTrue(any("como lista" in warning for warning in result["warnings"]))

    def test_invalid_figures_give_a_clear_message(self):
        from PIL import Image
        cmyk = self.root / "cmyk.jpg"
        Image.new("CMYK", (20, 20)).save(cmyk, "JPEG")
        truncated = self.root / "rota.png"
        truncated.write_bytes(make_png(self.root / "ok.png").read_bytes()[:30])
        for image in (cmyk, truncated):
            with self.assertRaises(ValueError) as caught:
                build_delivery(sample(blocks=[{"type": "figure", "title": "F", "path": str(image)}]),
                               cover_values(COVER, PROFILE), self.root, "f")
            self.assertIn("imagen", str(caught.exception))

    def test_tall_figures_fit_the_page(self):
        tall = make_png(self.root / "alta.png", size=(100, 2000))
        result, checks = self.build(sample(blocks=[{"type": "figure", "title": "Alta", "path": str(tall)}]))
        reader = PdfReader(str(result["pdf"]))
        self.assertEqual(checks["pages"], 4)  # portada, figura, referencias + texto inicial
        for page in reader.pages:
            for image in page.images:
                self.assertTrue(image)

    def test_template_tokens_in_body_code_are_allowed(self):
        self.build(sample(blocks=[{"type": "code", "text": "<title>{{ titulo }}</title> {{ anio }}"},
                                  {"type": "paragraph", "text": "En Jinja se escribe {{ titulo }}."}]))

    def test_page_breaks_never_create_blank_pages(self):
        blocks = sample().model_dump(exclude_none=True)["blocks"]
        brk = {"type": "page_break"}
        _, single = self.build(sample(references=[], blocks=[*blocks[:2], brk, *blocks[2:]]), name="a")
        _, repeated = self.build(sample(references=[], blocks=[*blocks[:2], brk, brk, brk, *blocks[2:], brk, brk]), name="b")
        self.assertEqual(single["pages"], repeated["pages"])
        _, references = self.build(sample(blocks=[*blocks, brk, brk]), name="c")
        _, plain = self.build(sample(), name="d")
        self.assertEqual(references["pages"], plain["pages"])

    def test_references_use_spanish_order(self):
        result, _ = self.build(sample(references=["Zapata, A. (2020).", "Álvarez, B. (2021).", "Benítez, C. (2019).",
                                                  "Ávila, D. (2018).", "álamo, E. (2017)."]))
        text = PdfReader(str(result["pdf"])).pages[-1].extract_text()
        order = [text.index(name) for name in ("álamo", "Álvarez", "Ávila", "Benítez", "Zapata")]
        self.assertEqual(order, sorted(order))

    def test_missing_glyphs_and_code_symbols(self):
        result, _ = self.build(sample(blocks=[{"type": "paragraph", "text": "Cohete 🚀 listo"},
                                              {"type": "code", "text": "x → y ≥ 0\n\tindentado"}]))
        self.assertTrue(any("🚀" in warning for warning in result["warnings"]), result["warnings"])
        text = PdfReader(str(result["pdf"])).pages[1].extract_text()
        self.assertIn("→", text)
        self.assertIn("    indentado", sample(blocks=[{"type": "code", "text": "\tindentado"}]).blocks[0].text)

    def test_each_student_takes_one_line_and_six_fit_on_the_cover(self):
        from moodle_tasks.pdf_render import LINE, PT

        def cover_positions(students, name):
            cover = CoverFields(**{**COVER.model_dump(), "estudiantes": students})
            result, checks = self.build(sample(references=[]), cover=cover, name=name)
            found = {}
            PdfReader(str(result["pdf"])).pages[0].extract_text(
                visitor_text=lambda text, cm, tm, font, size: found.setdefault(text.strip(), tm[5]) if text.strip() else None)
            return found, result

        one, _ = cover_positions(["Ana"], "uno")
        three, result = cover_positions(["Ana", "Luis", "Marta"], "tres")
        self.assertAlmostEqual(one["Carrera:"] - three["Carrera:"], 2 * LINE / PT, delta=0.5)
        for name in ("Ana", "Luis", "Marta"):
            self.assertIn(name, three)
        root = document_xml(result["docx"])
        paragraphs = [p for p in root.iter(W + "p") if "".join(n.text or "" for n in p.iter(W + "t")) in ("Ana", "Luis", "Marta")]
        spacing = [p.find(f"{W}pPr/{W}spacing").get(W + "after") for p in paragraphs]
        self.assertEqual(spacing[:2], ["0", "0"])
        self.assertNotEqual(spacing[2], "0")
        six, _ = cover_positions([f"Integrante {i}" for i in range(1, 7)], "seis")
        self.assertIn("2026", six)  # el año sigue en la portada (página 1)

    def test_markup_bypasses_and_parentheses(self):
        for text in ("**[mi repo](https://github.com/u/p)**", "[mi repo](https://github.com./u/p)"):
            with self.assertRaises(ValidationError):
                sample(blocks=[{"type": "paragraph", "text": text}])
        segments = parse_inline("[Python](https://en.wikipedia.org/wiki/Python_(lenguaje)). **https://a.test/x**")
        self.assertEqual(segments[0]["link"], "https://en.wikipedia.org/wiki/Python_(lenguaje)")
        self.assertEqual(segments[-1]["link"], "https://a.test/x")
        self.assertTrue(segments[-1]["bold"])
        self.assertEqual(sample(blocks=[{"type": "paragraph", "text": "a\x85b\x9bc"}]).blocks[0].text, "abc")
        self.assertEqual(safe_file_name("COM¹"), "_COM¹")
