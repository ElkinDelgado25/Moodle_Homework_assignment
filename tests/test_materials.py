"""Material de estudio de los cursos: elegir la materia, leer su índice de recursos y validar enlaces."""

import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401 - aísla las pruebas de la configuración real
from moodle_tasks.extract import extract_text
from moodle_tasks.materials import (latest_class, material_reference, match_courses, materials_from_rows,
                                    section_materials)

BASE = "https://moodle.test"
COURSES = {
    "7359": "A -- APLICACIONES MÓVILES HÍBRIDAS / SOFTWARE 2024",
    "12270": "B -- ESTRUCTURA DE DATOS / SOFTWARE 2024 - NS--202",
    "8330": "B -- VISUALIZACIÓN DE DATOS / SOFTWARE 2024 - NS--",
}


class CourseMatchTests(unittest.TestCase):
    def test_a_course_is_found_by_part_of_its_name_without_accents_or_case(self):
        self.assertEqual(match_courses(COURSES, "moviles hibridas"),
                         [("7359", "APLICACIONES MÓVILES HÍBRIDAS")])

    def test_a_course_is_found_by_its_id(self):
        self.assertEqual(match_courses(COURSES, "12270"), [("12270", "ESTRUCTURA DE DATOS")])

    def test_an_ambiguous_name_returns_every_candidate(self):
        self.assertEqual([course_id for course_id, _ in match_courses(COURSES, "datos")], ["12270", "8330"])

    def test_an_exact_subject_name_wins_over_partial_matches(self):
        courses = {"1": "A -- DATOS / SOFTWARE 2024", "2": "A -- ESTRUCTURA DE DATOS / SOFTWARE 2024"}
        self.assertEqual(match_courses(courses, "Datos"), [("1", "DATOS")])

    def test_an_unknown_id_never_matches_digits_inside_the_names(self):
        self.assertEqual(match_courses(COURSES, "2024"), [])

    def test_an_unknown_name_matches_nothing(self):
        self.assertEqual(match_courses(COURSES, "química"), [])


class MaterialReferenceTests(unittest.TestCase):
    def test_activity_links_of_the_configured_moodle_are_accepted(self):
        self.assertEqual(material_reference(f"{BASE}/mod/resource/view.php?id=482775", BASE), ("resource", 482775))
        self.assertEqual(material_reference(f"{BASE}/mod/folder/view.php?id=9#top", BASE), ("folder", 9))
        self.assertEqual(material_reference("https://u.test/moodle/mod/page/view.php?id=5", "https://u.test/moodle"),
                         ("page", 5))

    def test_other_sites_paths_and_ids_are_rejected(self):
        for url in ("https://other.test/mod/resource/view.php?id=1", f"{BASE}/course/view.php?id=1",
                    f"{BASE}/mod/resource/view.php?id=0", f"{BASE}/mod/resource/view.php?id=1&id=2",
                    f"{BASE}/mod/resource/view.php", f"{BASE}/pluginfile.php/1/mod_resource/content/1/a.pdf",
                    "javascript:alert(1)", "https://user@moodle.test/mod/page/view.php?id=1"):
            with self.assertRaises(ValueError, msg=url):
                material_reference(url, BASE)


class ResourceIndexTests(unittest.TestCase):
    def test_rows_keep_their_section_kind_and_file_type(self):
        rows = [
            {"section": "", "url": f"{BASE}/mod/resource/view.php?id=1", "name": "Proyecto final",
             "icon": f"{BASE}/theme/image.php/academi/core/1/f/pdf?filtericon=1", "description": "Guía del proyecto"},
            {"section": "", "url": "", "name": "", "icon": "", "description": ""},
            {"section": "Unidad 1", "url": f"{BASE}/mod/folder/view.php?id=2", "name": "Lecturas", "icon": "",
             "description": "x" * 500},
            {"section": "", "url": f"{BASE}/mod/url/view.php?id=3", "name": "Video", "icon": "", "description": ""},
            {"section": "", "url": "https://other.test/mod/page/view.php?id=4", "name": "Ajeno", "icon": "",
             "description": ""},
        ]
        materials = materials_from_rows(rows, BASE)
        self.assertEqual([(item["name"], item["kind"], item["section"]) for item in materials],
                         [("Proyecto final", "resource", ""), ("Lecturas", "folder", "Unidad 1"),
                          ("Video", "url", "Unidad 1")])
        self.assertEqual(materials[0]["file_type"], "pdf")
        self.assertNotIn("file_type", materials[1])
        self.assertEqual(len(materials[1]["description"]), 300)
        self.assertEqual(materials[2]["url"], f"{BASE}/mod/url/view.php?id=3")


def material(name: str, section: str, uploaded_at: str | None = None) -> dict:
    item = {"name": name, "kind": "resource", "section": section, "url": f"{BASE}/mod/resource/view.php?id={len(name)}"}
    if uploaded_at:
        item["uploaded_at"] = uploaded_at
    return item


class LatestClassTests(unittest.TestCase):
    def test_the_newest_upload_day_is_the_last_class_even_before_older_material(self):
        materials = [material("Sílabo", "", "2026-12-14T10:00:00"),
                     material("4.3 Errores", "Unidad 4", "2026-12-09T16:56:00"),
                     material("4.4 Empaquetado", "Unidad 4", "2026-12-08T11:13:00"),
                     material("4.5 Publicación", "Unidad 4", "2026-12-09T17:34:00"),
                     material("Proyecto final", "Proyecto", "2026-07-22T13:27:00")]
        selected, basis = latest_class(materials)
        self.assertEqual(basis, "date")
        self.assertEqual([item["name"] for item in selected], ["4.3 Errores", "4.5 Publicación"])

    def test_without_distinct_dates_the_last_material_of_the_course_is_used(self):
        materials = [material("Sílabo", "", "2026-10-15T09:28:00"),
                     *(material(f"Tema {number}", "Unidad 4", "2026-04-13T17:41:00") for number in range(4))]
        selected, basis = latest_class(materials)
        self.assertEqual((basis, [item["name"] for item in selected]), ("course_order", ["Tema 3"]))

    def test_many_files_uploaded_the_same_day_are_a_bulk_upload_and_only_the_newest_is_read(self):
        materials = [material("Unidad 2", "Unidad 2", "2026-10-01T08:00:00"),
                     material("3.3 Prototipos", "Unidad 3", "2026-11-25T07:51:04"),
                     material("4.1 Heurísticas", "Unidad 4", "2026-11-25T07:54:58"),
                     material("4.4 Accesibilidad", "Unidad 4", "2026-11-25T07:56:53"),
                     material("4.3 Métricas", "Unidad 4", "2026-11-25T07:56:14")]
        selected, basis = latest_class(materials)
        self.assertEqual((basis, [item["name"] for item in selected]), ("bulk_upload", ["4.4 Accesibilidad"]))

    def test_compressed_files_are_not_chosen_as_a_class(self):
        materials = [material("Recorridos", "Unidad 4"), {**material("Código del ABB", "Unidad 4"), "file_type": "archive"}]
        self.assertEqual(latest_class(materials), ([materials[0]], "course_order"))

    def test_undated_material_falls_back_to_the_course_order(self):
        materials = [material("Lectura", "Unidad 1"), {**material("Video", "Unidad 2"), "kind": "url"}]
        self.assertEqual(latest_class(materials), ([materials[1]], "course_order"))

    def test_a_course_without_named_sections_still_has_a_last_class(self):
        materials = [material("Clase 1", ""), material("Clase 2", "")]
        self.assertEqual(latest_class(materials), ([materials[1]], "course_order"))

    def test_an_empty_course_has_no_last_class(self):
        self.assertEqual(latest_class([]), ([], "none"))


class SectionTests(unittest.TestCase):
    def test_a_unit_is_found_by_number_or_name_without_its_archives(self):
        materials = [material("Sílabo", ""), material("Listas", "Unidad 2. Listas enlazadas"),
                     {**material("Código", "Unidad 2. Listas enlazadas"), "file_type": "archive"},
                     material("Pilas", "Unidad 3. Pilas y colas")]
        self.assertEqual([item["name"] for item in section_materials(materials, "unidad 2")], ["Listas"])
        self.assertEqual([item["name"] for item in section_materials(materials, "pilas y colas")], ["Pilas"])
        self.assertEqual(section_materials(materials, "Unidad 9"), [])

    def test_unit_one_does_not_match_unit_ten(self):
        materials = [material("Intro", "Unidad 1"), material("Final", "Unidad 10")]
        self.assertEqual([item["name"] for item in section_materials(materials, "Unidad 1")], ["Intro"])


class TextOffsetTests(unittest.TestCase):
    def test_text_can_be_read_from_an_offset(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "apuntes.txt"
            path.write_text("abcdefghij", encoding="utf-8")
            self.assertEqual(extract_text(path, 4, 3), {"text": "defg", "text_chars": 10, "text_truncated": True})
            self.assertEqual(extract_text(path, 4, 8), {"text": "ij", "text_chars": 10})


if __name__ == "__main__":
    unittest.main()
