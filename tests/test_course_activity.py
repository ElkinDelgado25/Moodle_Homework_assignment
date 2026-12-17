"""Notas, progreso, foros, grupo, agenda y mensajes: lectura de lo que muestra Moodle, sin red."""

import unittest
from datetime import datetime

import helpers  # noqa: F401 - aísla las pruebas de la configuración real
from moodle_tasks.forums import (already_posted, author_id, confirmation_token, is_announcements, posts_from_nodes,
                                 reply_html)
from moodle_tasks.grades import assignment_progress, grade_items_from_rows, overview_from_rows
from moodle_tasks.notifications import conversations_from_service, events_from_service, notifications_from_service
from moodle_tasks.people import group_from_rows

BASE = "https://moodle.test"


def cell(cls: str, text: str) -> dict:
    return {"cls": cls, "text": text}


class GradeTests(unittest.TestCase):
    def test_the_overview_lists_each_course_with_its_grade(self):
        rows = [
            {"cells": ["A -- AUDITORÍA DE SOFTWARE / SOFTWARE 2024 - NS--20262-1", "7,61"],
             "url": f"{BASE}/course/user.php?mode=grade&id=13725&user=5"},
            {"cells": ["B -- ESTRUCTURA DE DATOS / SOFTWARE 2024 - NS--20262-1", "-"],
             "url": f"{BASE}/course/user.php?mode=grade&id=12270&user=5"},
            {"cells": [""], "url": None},
        ]
        self.assertEqual(overview_from_rows(rows, BASE), [
            {"course_id": 13725, "course": "AUDITORÍA DE SOFTWARE", "grade": "7,61"},
            {"course_id": 12270, "course": "ESTRUCTURA DE DATOS", "grade": None},
        ])

    def test_grade_items_keep_their_category_and_columns(self):
        rows = [
            [cell("level1 d1 category column-itemname", "A -- AUDITORÍA DE SOFTWARE")],
            [cell("level1 d1 cell c0 lastcol", "")],
            [cell("level3 d3 category column-itemname", "P1")],
            [cell("level4 d4 category column-itemname", "P1 - Actuación (Actividades de docencia)")],
            [cell("level5 item column-itemname cell c0", "TAREA\nExposición grupal"),
             cell("level5 item itemcenter column-weight", "25,00 %"),
             cell("level5 item itemcenter gradepass column-grade", "9,50"),
             cell("level5 item itemcenter column-range", "0–10"),
             cell("level5 item itemcenter column-percentage", "95,00 %"),
             cell("level5 item feedbacktext column-feedback", "Buen trabajo"),
             cell("level5 item itemcenter column-contributiontocoursetotal", "23,75 %")],
            [cell("level5 item column-itemname cell c0", "CUESTIONARIO\nEvaluación de la Unidad 1"),
             cell("level5 item itemcenter column-grade", "-")],
            [cell("level4 d4 baggt column-itemname", "Total P1"), cell("level4 column-grade", "8,10")],
        ]
        items = grade_items_from_rows(rows)
        self.assertEqual(items[0], {
            "name": "Exposición grupal", "type": "TAREA", "category": "P1 › P1 - Actuación (Actividades de docencia)",
            "weight": "25,00 %", "grade": "9,50", "range": "0–10", "percentage": "95,00 %",
            "feedback": "Buen trabajo", "contribution": "23,75 %"})
        self.assertEqual((items[1]["name"], items[1]["grade"]), ("Evaluación de la Unidad 1", None))
        self.assertEqual((items[2]["name"], items[2]["type"], items[2]["category"], items[2]["grade"]),
                         ("Total P1", "", "P1", "8,10"))

    def test_progress_counts_submitted_and_lists_pending_assignments(self):
        headers = ["Sección", "Tareas", "Fecha de entrega", "Entrega", "Calificación"]
        rows = [
            {"cells": ["Unidad 1", "Práctica 1", "1 de septiembre de 2026, 09:45", "Enviado para calificar", "9,00"],
             "url": f"{BASE}/mod/assign/view.php?id=1"},
            {"cells": ["", "Práctica 2", "8 de septiembre de 2026, 09:45", "No entregado", "-"],
             "url": f"{BASE}/mod/assign/view.php?id=2"},
            {"cells": ["", "Exposición", "", "", "8,00"], "url": f"{BASE}/mod/assign/view.php?id=3"},
            {"cells": [""], "url": None},
        ]
        progress = assignment_progress(headers, rows, BASE)
        self.assertEqual((progress["total"], progress["submitted"], progress["graded"]), (3, 1, 2))
        self.assertEqual(progress["pending"], [{"assignment_id": 2, "title": "Práctica 2",
                                                "due": "8 de septiembre de 2026, 09:45", "status": "No entregado"}])


class ForumTests(unittest.TestCase):
    def test_announcement_forums_are_recognized_by_name(self):
        self.assertTrue(is_announcements("Avisos"))
        self.assertTrue(is_announcements("Anuncios del curso"))
        self.assertFalse(is_announcements("Debate al sílabo"))

    def test_posts_are_cleaned_and_keep_their_ids(self):
        nodes = [{"id": "189388", "header": "Debate del silabo\nde ALAY ZAMBRANO HECTOR - martes, 15 de septiembre de 2026",
                  "content": "  El sílabo me parece   acorde.\n\n\nGracias  "},
                 {"id": "", "header": "", "content": "sin id"}]
        self.assertEqual(posts_from_nodes(nodes), [{
            "post_id": 189388, "header": "Debate del silabo\nde ALAY ZAMBRANO HECTOR - martes, 15 de septiembre de 2026",
            "content": "El sílabo me parece acorde.\n\nGracias"}])

    def test_a_reply_is_escaped_html_with_its_paragraphs(self):
        self.assertEqual(reply_html("Hola <profe>\n\nGracias & saludos"),
                         "<p>Hola &lt;profe&gt;</p><p>Gracias &amp; saludos</p>")

    def test_the_same_reply_is_not_posted_twice(self):
        posts = [{"post_id": 1, "header": "", "content": "Hola profe\n\nGracias", "mine": True}]
        self.assertTrue(already_posted(posts, "Hola  profe\nGracias"))
        self.assertFalse(already_posted(posts, "Otra respuesta"))

    def test_only_the_whole_text_of_an_own_post_counts_as_already_posted(self):
        classmate = {"post_id": 1, "header": "", "content": "Gracias", "mine": False}
        longer = {"post_id": 2, "header": "", "content": "Muchas gracias", "mine": True}
        self.assertFalse(already_posted([classmate], "Gracias"))
        # Antes bastaba con que un mensaje terminara igual: «Muchas gracias» bloqueaba «Gracias».
        self.assertFalse(already_posted([longer], "gracias"))
        # Sin autor conocido se compara igual: es preferible no publicar a publicar dos veces.
        self.assertTrue(already_posted([{"post_id": 3, "header": "", "content": "Gracias"}], "gracias"))

    def test_a_truncated_own_post_is_compared_by_its_beginning(self):
        post = {"post_id": 1, "header": "", "content": "Primera parte de", "truncated": True, "mine": True}
        self.assertTrue(already_posted([post], "Primera parte de un mensaje largo"))
        self.assertFalse(already_posted([post], "Otra cosa"))

    def test_posts_know_which_ones_the_student_wrote(self):
        nodes = [{"id": "10", "header": "Tema de Ana", "author": f"{BASE}/user/view.php?id=9&course=7", "content": "Hola"},
                 {"id": "11", "header": "Re: Tema", "author": f"{BASE}/user/view.php?id=5&course=7", "content": "Gracias"},
                 {"id": "12", "header": "Re: Tema", "author": "", "content": "x" * 4_500}]
        posts = posts_from_nodes(nodes, user_id=5)
        self.assertEqual([post.get("mine") for post in posts], [False, True, None])
        self.assertEqual((len(posts[2]["content"]), posts[2]["truncated"]), (4_000, True))
        self.assertEqual([author_id(node["author"]) for node in nodes], [9, 5, None])

    def test_the_confirmation_token_signs_the_discussion_the_parent_and_the_text(self):
        token = confirmation_token(900, 501, "<p>Gracias</p>")
        self.assertEqual(token, confirmation_token(900, 501, "<p>Gracias</p>"))
        self.assertEqual(len({token, confirmation_token(901, 501, "<p>Gracias</p>"),
                              confirmation_token(900, 502, "<p>Gracias</p>"),
                              confirmation_token(900, 501, "<p>Gracias.</p>")}), 4)


class GroupTests(unittest.TestCase):
    def test_my_group_lists_its_members_and_the_teachers_without_contact_data(self):
        rows = [
            {"user_id": 5, "name": "CASTRO QUIJIJE CRISTOPHER", "roles": "Estudiante", "groups": "Grupo 8"},
            {"user_id": 6, "name": "ALAVA GRESELY TAYLOR", "roles": "Estudiante", "groups": "Grupo 6"},
            {"user_id": 7, "name": "MERO ANDERSON", "roles": "Estudiante", "groups": "Grupo 8, Grupo 2"},
            {"user_id": 8, "name": "PÉREZ ANA", "roles": "Profesor", "groups": "No hay grupos"},
        ]
        self.assertEqual(group_from_rows(rows, 5), {
            "groups": ["Grupo 8"], "members": ["CASTRO QUIJIJE CRISTOPHER", "MERO ANDERSON"], "teachers": ["PÉREZ ANA"]})

    def test_without_a_group_the_members_are_empty(self):
        rows = [{"user_id": 5, "name": "CASTRO", "roles": "Estudiante", "groups": "No hay grupos"}]
        self.assertEqual(group_from_rows(rows, 5), {"groups": [], "members": [], "teachers": []})


class NotificationTests(unittest.TestCase):
    def test_upcoming_events_keep_course_type_and_local_time(self):
        start = datetime(2026, 12, 16, 7, 0)
        events = [{"name": "Asistencia", "modulename": "attendance", "activitystr": "Asistencia requiere acción",
                   "timestart": int(start.timestamp()), "timeduration": 3600, "url": f"{BASE}/mod/attendance/view.php?id=1",
                   "course": {"fullname": "A -- APLICACIONES MÓVILES HÍBRIDAS / SOFTWARE 2024 - NS--20262-1"},
                   "description": "<p>SC-16-Miércoles</p>", "location": ""}]
        self.assertEqual(events_from_service(events), [{
            "name": "Asistencia", "type": "attendance", "action": "Asistencia requiere acción",
            "starts_at": "2026-12-16T07:00:00", "ends_at": "2026-12-16T08:00:00", "course": "APLICACIONES MÓVILES HÍBRIDAS",
            "url": f"{BASE}/mod/attendance/view.php?id=1", "description": "SC-16-Miércoles"}])

    def test_notifications_are_plain_text_with_their_state(self):
        created = datetime(2026, 12, 15, 9, 30)
        items = [{"subject": "Nueva calificación", "text": "<p>Tu tarea fue <b>calificada</b></p>",
                  "timecreated": int(created.timestamp()), "read": False, "contexturl": f"{BASE}/mod/assign/view.php?id=2"}]
        self.assertEqual(notifications_from_service(items), [{
            "subject": "Nueva calificación", "text": "Tu tarea fue calificada", "created_at": "2026-12-15T09:30:00",
            "read": False, "url": f"{BASE}/mod/assign/view.php?id=2"}])

    def test_conversations_name_the_other_people_and_the_last_message(self):
        sent = datetime(2026, 12, 14, 18, 0)
        items = [{"name": "", "unreadcount": 2, "members": [{"id": 5, "fullname": "YO"}, {"id": 9, "fullname": "PÉREZ ANA"}],
                  "messages": [{"text": "<p>Revisen el foro</p>", "timecreated": int(sent.timestamp())}]}]
        self.assertEqual(conversations_from_service(items, 5), [{
            "with": "PÉREZ ANA", "unread": 2, "last_message": "Revisen el foro", "sent_at": "2026-12-14T18:00:00"}])


if __name__ == "__main__":
    unittest.main()
