"""Tests the actions in temporary folders. Nothing is opened or played.

    python -m unittest discover tests
"""

import sys
import tempfile
import unittest
import urllib.parse
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from my_buddy import actions, music, outlook, teams  # noqa: E402
from my_buddy.actions import ActionError  # noqa: E402
from my_buddy.outgoing import SendError, namesakes  # noqa: E402


class Actions(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        for name in ("Popen", "run"):
            patch = mock.patch.object(actions.subprocess, name)
            setattr(self, name.lower(), patch.start())
            self.addCleanup(patch.stop)
        patch = mock.patch.object(actions.os, "startfile")
        self.startfile = patch.start()
        self.addCleanup(patch.stop)

    def file(self, name, text="hello"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, "utf-8")
        return str(path)

    # --- finding and reading ---

    def test_finds_a_repo_by_its_spoken_name(self):
        (self.root / "work" / "my-buddy" / ".git").mkdir(parents=True)
        (self.root / "my buddy notes").mkdir()
        args = {"name": "my buddy", "kind": "repo", "folder": str(self.root)}
        self.assertIn("my-buddy", actions.find(args))
        self.assertNotIn("notes", actions.find(args))

    def test_generated_folders_are_skipped(self):
        self.file("node_modules/report.txt")
        self.assertIn("Nothing found", actions.find({"name": "report", "folder": str(self.root)}))

    def test_reads_text_and_word_files(self):
        self.assertEqual(actions.read_file({"path": self.file("a.txt", "caf\u00e9")}), "caf\u00e9")
        word = self.root / "b.docx"
        space = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        with zipfile.ZipFile(word, "w") as archive:
            archive.writestr(
                "word/document.xml",
                f'<w:document xmlns:w="{space}"><w:p><w:t>Hello</w:t></w:p></w:document>',
            )
        self.assertEqual(actions.read_file({"path": str(word)}), "Hello")

    def test_long_files_come_in_parts(self):
        path = self.file("long.txt", "x" * (actions.MAX_TEXT + 10))
        self.assertIn(f"start={actions.MAX_TEXT}", actions.read_file({"path": path}))
        rest = actions.read_file({"path": path, "start": actions.MAX_TEXT})
        self.assertEqual(rest, "x" * 10)

    def test_search_skips_private_files(self):
        self.file("app.log", "ok\nError: timeout")
        self.file(".env", "Error: my-secret")
        found = actions.search_text({"folder": str(self.root), "text": "error"})
        self.assertIn("app.log:2", found)
        self.assertNotIn("my-secret", found)

    def test_private_files_are_not_read(self):
        for name in (".env", ".env.local", "server.pem", ".ssh/config", ".kube/config",
                     "id_rsa", "prod-kubeconfig.yaml", "passwords.txt", "auth.json",
                     ".git-credentials", "client_secret.json"):
            with self.subTest(name), self.assertRaises(ActionError):
                actions.read_file({"path": self.file(name)})
        actions.read_file({"path": self.file(".env.example")})
        actions.read_file({"path": self.file("keyboard.md")})

    def test_network_and_relative_paths_are_refused(self):
        for path in (r"\\server\share\a.txt", "//server/share", "notes.txt"):
            with self.subTest(path), self.assertRaises(ActionError):
                actions.read_file({"path": path})

    # --- opening ---

    def test_programs_and_scripts_are_never_started(self):
        for name in ("setup.exe", "run.bat", "a.ps1", "b.lnk", "c.py", "d.js", "e.html", "f.docm"):
            actions.open_path({"path": self.file(name)})
        self.startfile.assert_not_called()
        self.assertTrue(all("/select," in str(call) for call in self.popen.call_args_list))
        actions.open_path({"path": self.file("plan.pdf")})
        self.startfile.assert_called_once()

    def test_open_app_picks_the_right_one(self):
        apps = [{"Name": n, "AppID": n} for n in ("Outlook (classic)", "Outlook", "Uninstall Foo")]
        with mock.patch.object(actions, "_apps", apps):
            self.assertEqual(actions.open_app({"name": "outlook"}), "Opened Outlook.")
            with self.assertRaises(ActionError):
                actions.open_app({"name": "foo"})

    def open_in_cursor(self, in_front=True, **args):
        with (mock.patch.object(actions, "_cursor_program", lambda: "cursor.exe"),
              mock.patch.object(actions, "_cursor_in_front", lambda name: in_front),
              mock.patch.object(actions.time, "sleep"),
              mock.patch.object(actions.time, "monotonic", side_effect=range(0, 1000, 5))):
            return actions.open_in_cursor({"folder": str(self.root), **args})

    def test_kubeconfig_is_passed_by_location_only(self):
        config = self.file(".kube/config", "token: abc123")
        self.open_in_cursor(task="Find out why login fails", kubeconfig=config)
        link = urllib.parse.unquote(self.startfile.call_args.args[0])
        self.assertIn(config, link)
        self.assertIn("Ask me before you change", link)
        self.assertNotIn("abc123", link)

    def test_task_is_not_sent_to_the_wrong_window(self):
        result = self.open_in_cursor(in_front=False, task="Fix it")
        self.startfile.assert_not_called()
        self.assertIn("Fix it", result)

    def test_the_right_song_is_picked(self):
        names = ["Play", "Search", "Play Some Song - Club Remix", "Play Another One",
                 'Play Some Song (From "A Film")', "Play Some Song (Live)"]
        self.assertEqual(music.pick(names, "some song"), 4)
        self.assertEqual(music.pick(names, "some song remix"), None)
        self.assertEqual(music.pick(names, "some song club remix"), 2)
        self.assertEqual(music.pick(names, "missing"), None)
        self.assertEqual(music.pick(names, ""), None)

    def test_music_problems_are_reported(self):
        with mock.patch.object(music, "play", side_effect=music.MusicError("No button.")):
            with self.assertRaisesRegex(ActionError, "No button"):
                actions.play_music({"song": "x"})

    def teams_message(self, people, person, message="hello"):
        prepared = []
        tools = actions.as_tools(lambda name: None, lambda: False,
                                 lambda m: prepared.append((m.person, m.text)), "Jane Doe")
        tool = next(t for t in tools if t.name == "teams_message")
        with (mock.patch.object(teams, "find_people", return_value=people),
              mock.patch.object(teams, "send") as send):
            reply = tool.execute({"person": person, "message": message})
        send.assert_not_called()  # The model can only prepare a message.
        return prepared, reply

    def test_a_message_is_only_prepared(self):
        prepared, reply = self.teams_message(["Doe, Jane (JDOE)"], "jane doe")
        self.assertEqual(prepared, [("Doe, Jane (JDOE)", "hello")])
        self.assertIn("NOT sent", reply)

    def test_the_best_match_is_chosen_and_namesakes_are_mentioned(self):
        people = ["Doe, John (JOHND)", "Doe, Jane (JDOE)", "Doe, Jane (JANED)"]
        prepared, reply = self.teams_message(people, "jane doe")
        self.assertEqual(prepared, [("Doe, Jane (JDOE)", "hello")])
        self.assertIn("JANED", namesakes(people, "Doe, Jane (JDOE)"))
        prepared, _ = self.teams_message(people, "Doe, Jane (JANED)")
        self.assertEqual(prepared, [("Doe, Jane (JANED)", "hello")])
        prepared, _ = self.teams_message(people, "jain doe")  # Slightly misheard.
        self.assertEqual(prepared, [("Doe, Jane (JDOE)", "hello")])

    def test_a_very_different_name_is_not_used(self):
        with self.subTest():
            prepared, reply = self.teams_message(["Smith, Robert (RSMITH)"], "jane doe")
            self.assertEqual(prepared, [])
            self.assertIn("Not done", reply)

    def test_the_real_reason_is_given_when_an_app_is_missing(self):
        self.startfile.side_effect = OSError
        with (mock.patch.object(teams.screen, "find_window", return_value=0),
              mock.patch.object(outlook.screen, "find_windows", return_value=[])):
            with self.assertRaisesRegex(SendError, "installed"):
                teams.send("Doe, Jane (JDOE)", "hello")
            with self.assertRaisesRegex(SendError, "email app"):
                outlook.prepare("jane", "Plan", "Hi")

    def test_an_email_is_only_drafted(self):
        draft = outlook.Draft(1, "Doe, Jane - jane@example.org", "jane@example.org", [])
        prepared = []
        tools = actions.as_tools(lambda name: None, lambda: False, prepared.append)
        tool = next(t for t in tools if t.name == "email")
        with (mock.patch.object(outlook, "prepare", return_value=draft),
              mock.patch.object(outlook, "send") as send):
            reply = tool.execute({"person": "jane", "subject": "Plan", "body": "Hi Jane"})
            send.assert_not_called()  # The model can only prepare it.
            self.assertIn("NOT sent", reply)
            summary = prepared[0].summary()
            for part in ("jane@example.org", "Subject: Plan", "Hi Jane"):
                self.assertIn(part, summary)
            prepared[0].send()
            send.assert_called_once_with(draft, "Plan", "Hi Jane")

    def test_nothing_runs_after_the_user_cancels(self):
        started = []
        tools = {t.name: t for t in actions.as_tools(started.append, lambda: True)}
        self.assertIn("cancelled", tools["play_music"].execute({"song": "x"}))
        self.assertEqual(started, [])
        self.startfile.assert_not_called()


if __name__ == "__main__":
    unittest.main()
