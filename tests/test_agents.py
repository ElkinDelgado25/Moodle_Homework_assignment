import json
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

import helpers  # noqa: F401 - aísla las pruebas de la configuración real
from moodle_tasks.agents import (
    AGENTS,
    AgentDetection,
    detect_agents,
    ordered_agents,
    register_agent,
    synchronize_agents,
)


class AgentTests(unittest.TestCase):
    def test_menu_lists_agents_alphabetically_with_cursor_before_antigravity(self):
        labels = list(ordered_agents().values())
        self.assertEqual(labels, sorted(labels, key=str.casefold))
        self.assertEqual(
            list(ordered_agents()),
            ["claude", "codex", "copilot", "cursor", "antigravity"],
        )
        self.assertLess(labels.index("Cursor"), labels.index("Google Antigravity"))
        self.assertEqual(len(ordered_agents()), len(AGENTS))

    def test_sync_updates_installed_and_existing_agents_and_isolates_invalid_configs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old_account = root / "other-account/credentials.env"
            (root / "codex").write_text(
                '[mcp_servers.other]\ncommand="other"\n[mcp_servers.moodle]\ncommand="old-python"\n'
                f'args=["serve", "--env-file", {json.dumps(str(old_account))}]\n'
            )
            broken = '{"private-setting":"secret-value",'
            (root / "claude").write_text(broken)
            detected = {agent: AgentDetection("No detectado") for agent in AGENTS}
            detected.update(codex=AgentDetection("Configuración encontrada", True),
                            claude=AgentDetection("Instalado", installed=True),
                            cursor=AgentDetection("Instalado", installed=True))
            with patch("moodle_tasks.agents.agent_config_file", side_effect=lambda agent: root / agent), patch(
                "moodle_tasks.agents.detect_agents", return_value=detected
            ):
                result = synchronize_agents(root / "credentials.env")
            self.assertEqual(set(result.paths), {"codex", "cursor"})
            self.assertEqual(set(result.errors), {"claude"})
            self.assertNotIn("secret-value", str(result))
            self.assertEqual((root / "claude").read_text(), broken)
            codex = tomllib.loads((root / "codex").read_text())["mcp_servers"]
            self.assertIn("other", codex)
            self.assertEqual(Path(codex["moodle"]["args"][-1]).resolve(), old_account.resolve())
            cursor = json.loads((root / "cursor").read_text())["mcpServers"]["moodle"]
            self.assertEqual(Path(cursor["args"][-1]).resolve(), (root / "credentials.env").resolve())
            self.assertFalse((root / "copilot").exists())
            self.assertFalse((root / "antigravity").exists())

    def test_sync_selected_profile_also_refreshes_global_config_and_other_agents(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            detected = {agent: AgentDetection("No detectado") for agent in AGENTS}
            detected["codex"] = AgentDetection("Instalado", installed=True)
            detected["cursor"] = AgentDetection("Instalado", installed=True)
            with patch("moodle_tasks.agents.agent_config_file", side_effect=lambda agent: root / agent), patch(
                "moodle_tasks.agents.detect_agents", return_value=detected
            ):
                result = synchronize_agents(root / "credentials.env", selected_agent="codex",
                                            selected_config=root / "custom-profile.toml")
            self.assertEqual(result.paths["codex"], [root / "codex", root / "custom-profile.toml"])
            self.assertIn("cursor", result.paths)
            self.assertFalse(result.errors)

    def test_empty_json_configurations_are_initialized_and_windows_bom_is_accepted(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for agent in ("antigravity", "claude", "copilot"):
                for content in ("", " \n\t", "\ufeff", '\ufeff{"other_setting": true}'):
                    with self.subTest(agent=agent, content=content):
                        path = root / agent
                        path.write_text(content, encoding="utf-8")
                        register_agent(agent, root / "credentials.env", path)
                        document = json.loads(path.read_text(encoding="utf-8"))
                        key = "servers" if agent == "copilot" else "mcpServers"
                        self.assertIn("moodle", document[key])
                        if "other_setting" in content:
                            self.assertTrue(document["other_setting"])

    def test_invalid_antigravity_json_has_a_helpful_message_without_overwriting_it(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mcp_config.json"
            original = '{"mcpServers":'
            path.write_text(original, encoding="utf-8")
            with self.assertRaises(ValueError) as caught:
                register_agent("antigravity", Path(directory) / "credentials.env", path)
            self.assertIn("Google Antigravity", str(caught.exception))
            self.assertIn(str(path), str(caught.exception))
            self.assertIn("línea 1", str(caught.exception))
            self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_detection_distinguishes_commands_configurations_and_existing_moodle(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "codex").write_text('[mcp_servers.moodle]\ncommand="python"\n', encoding="utf-8")
            (root / "claude").write_text('{"mcpServers":{"moodle":{"command":"python"}}}', encoding="utf-8")
            (root / "antigravity").write_text('invalid json', encoding="utf-8")
            (root / ".cursor").mkdir()  # «agent» solo cuenta como Cursor si existe su carpeta personal
            with patch("moodle_tasks.agents.agent_config_file", side_effect=lambda agent: root / agent), patch("moodle_tasks.agents.shutil.which", side_effect=lambda name: "/bin/" + name if name in ("codex", "agent", "agy") else None), patch("pathlib.Path.home", return_value=root):
                result = detect_agents()
            self.assertEqual(result["codex"].availability, "Instalado")
            self.assertTrue(result["codex"].moodle_configured)
            self.assertEqual(result["claude"].availability, "Configuración encontrada")
            self.assertTrue(result["claude"].moodle_configured)
            self.assertEqual(result["cursor"].availability, "Instalado")
            self.assertEqual(result["antigravity"].availability, "Instalado")
            self.assertFalse(result["antigravity"].moodle_configured)
            self.assertEqual(result["copilot"].availability, "No detectado")

    def test_vscode_alone_does_not_confirm_copilot(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch("moodle_tasks.agents.agent_config_file", side_effect=lambda agent: root / agent), patch("moodle_tasks.agents.shutil.which", side_effect=lambda name: "code" if name == "code" else None), patch("pathlib.Path.home", return_value=root):
                self.assertEqual(detect_agents()["copilot"].availability, "VS Code instalado; Copilot sin confirmar")
                (root / ".vscode/extensions/github.copilot-chat-1.0").mkdir(parents=True)
                self.assertEqual(detect_agents()["copilot"].availability, "Instalado")

    def test_each_agent_keeps_existing_configuration_and_omits_credentials(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for agent in AGENTS:
                with self.subTest(agent=agent):
                    path = root / agent
                    if agent == "codex":
                        path.write_text('# comentario\nmodel = "example"\n[mcp_servers.other]\ncommand = "other"\n')
                    else:
                        key = "servers" if agent == "copilot" else "mcpServers"
                        path.write_text(json.dumps({"other_setting": True, key: {"other": {"command": "other"}}}))
                    register_agent(agent, root / "credentials.env", path)
                    first = path.read_text()
                    register_agent(agent, root / "credentials.env", path)
                    self.assertEqual(path.read_text(), first)
                    if agent == "codex":
                        data = tomllib.loads(first)
                        self.assertIn('# comentario', first)
                        self.assertEqual(data["model"], "example")
                        servers = data["mcp_servers"]
                        self.assertEqual(servers["moodle"]["tool_timeout_sec"], 300)
                    else:
                        data = json.loads(first)
                        self.assertTrue(data["other_setting"])
                        servers = data[key]
                    self.assertIn("other", servers)
                    self.assertIn("--env-file", servers["moodle"]["args"])
                    self.assertNotIn("MOODLE_PASSWORD", first)

    def test_registration_keeps_changes_the_client_writes_at_the_same_time(self):
        from moodle_tasks import agents

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".claude.json"
            path.write_text(json.dumps({"numStartups": 1}))
            prepare = agents._registered_config

            def client_writes_meanwhile(agent, config, original, entry):
                content = prepare(agent, config, original, entry)
                if json.loads(original)["numStartups"] == 1:
                    path.write_text(json.dumps({"numStartups": 2}))
                return content

            with patch("moodle_tasks.agents._registered_config", side_effect=client_writes_meanwhile):
                register_agent("claude", Path(directory) / "credentials.env", path)
            data = json.loads(path.read_text())
            self.assertEqual(data["numStartups"], 2)
            self.assertIn("moodle", data["mcpServers"])

    def test_registration_gives_up_if_the_file_never_stops_changing(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text("{}")
            with patch("moodle_tasks.agents.read_bytes", return_value=b"{}"), \
                    patch("moodle_tasks.storage.read_bytes", return_value=b'{"otro": 1}'), \
                    self.assertRaises(RuntimeError):
                register_agent("cursor", Path(directory) / "credentials.env", path)
            self.assertEqual(path.read_text(), "{}")

    def test_broken_configuration_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            for agent in AGENTS:
                path = Path(directory) / agent
                path.write_text("invalid configuration")
                with self.subTest(agent=agent), self.assertRaises(ValueError):
                    register_agent(agent, Path(directory) / "credentials.env", path)
                self.assertEqual(path.read_text(), "invalid configuration")

class CursorDetectionTests(unittest.TestCase):
    def detect(self, commands, with_cursor_folder):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            if with_cursor_folder:
                (root / ".cursor").mkdir()
            with patch("moodle_tasks.agents.agent_config_file", side_effect=lambda agent: root / "sin-config" / agent), \
                    patch("moodle_tasks.agents.shutil.which",
                          side_effect=lambda name: "/bin/" + name if name in commands else None), \
                    patch("pathlib.Path.home", return_value=root):
                return detect_agents()["cursor"]

    def test_a_generic_agent_command_alone_is_not_cursor(self):
        self.assertFalse(self.detect({"agent"}, with_cursor_folder=False).installed)

    def test_agent_counts_as_cursor_when_its_folder_exists(self):
        self.assertTrue(self.detect({"agent"}, with_cursor_folder=True).installed)

    def test_cursor_agent_and_cursor_are_enough_by_themselves(self):
        for command in ("cursor-agent", "cursor"):
            with self.subTest(command=command):
                self.assertTrue(self.detect({command}, with_cursor_folder=False).installed)
