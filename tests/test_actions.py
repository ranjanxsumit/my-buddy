"""Tests the actions in temporary folders. Nothing is opened or played.

    python -m unittest discover tests
"""

import json
import sys
import tempfile
import unittest
import urllib.parse
import zipfile
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from openpyxl import Workbook  # noqa: E402

from my_buddy import actions, commands, excel, github, music, outlook, tasks, teams  # noqa: E402
from my_buddy.actions import ActionError  # noqa: E402
from my_buddy.memory import Memory  # noqa: E402
from my_buddy.outgoing import Outgoing, SendError, namesakes, together  # noqa: E402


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
        text = "caf\u00e9 " * 10_000
        path, start, seen = self.file("long.txt", text), 0, ""
        while True:
            part = actions.read_file({"path": path, "start": start})
            self.assertLess(len(part.encode("utf-8")), 39_000)  # More never arrives.
            body, cut, rest = part.partition("\n[Cut here.")
            seen += body
            if not cut:
                break
            start = int(rest.split("start=")[1].split(".")[0])
        self.assertEqual(seen, text)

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

    def ask_github(self, answers, **args):
        """Run the github action with made-up answers from gh. Returns (text, calls)."""
        calls = []

        def gh(*arguments):
            calls.append(arguments)
            return answers.pop(0)

        github._people.clear()
        config = mock.Mock(github_repos=["example/demo-app"])
        with (mock.patch.object(github, "_gh", gh),
              mock.patch.object(github.settings, "load", return_value=config)):
            return github.github({"repo": "demo app", **args}), calls

    AUTHORS = [{"author": {"login": "jdoe1", "name": "Doe, Jane"}},
               {"author": {"login": "jsmith", "name": "Smith, John"}},
               {"author": {"login": "bot", "name": "", "is_bot": True}}]

    def test_github_finds_a_person_by_spoken_name(self):
        pull = {"number": 7, "title": "Fix login", "state": "OPEN", "isDraft": False,
                "author": {"login": "jdoe1", "name": "Doe, Jane"}, "createdAt": "2026-01-02",
                "updatedAt": "2026-01-03", "url": "https://example.org/7"}
        text, calls = self.ask_github(
            [self.AUTHORS, [pull]], what="pull_requests", person="jane", state="all"
        )
        self.assertIn("#7 Fix login", text)
        self.assertEqual(calls[1][-2:], ("--author", "jdoe1"))

    def test_github_does_not_guess_an_unknown_person(self):
        with self.assertRaisesRegex(github.GitHubError, "Smith, John"):
            self.ask_github([self.AUTHORS], what="commits", person="Wilhelmina")

    def test_github_reads_only_the_repos_that_are_set_up(self):
        for repo in ("other", "someone/else", "--help", ""):
            with self.subTest(repo), self.assertRaises(github.GitHubError):
                self.ask_github([], what="people", repo=repo)

    def test_github_only_ever_reads(self):
        calls = []
        for answers, args in (
            ([self.AUTHORS], {"what": "people"}),
            ([[]], {"what": "pull_requests"}),
            ([[]], {"what": "commits"}),
        ):
            calls += self.ask_github(answers, **args)[1]
        for call in calls:
            self.assertTrue(call[:2] == ("pr", "list") or call[0] == "api", call)
            self.assertFalse({"-X", "--method", "-f", "-F", "--input"} & set(call), call)

    PULL = {"title": "Fix login", "state": "OPEN", "author": {"login": "jdoe1", "name": "Doe, Jane"},
            "headRefOid": "abc", "additions": 3, "deletions": 1, "changedFiles": 1,
            "statusCheckRollup": [{"conclusion": "SUCCESS"}, {"conclusion": "FAILURE"}]}

    def prepare_approval(self, answers, **args):
        github._code.clear()
        prepared = []
        config = mock.Mock(github_repos=["example/demo-app"])
        with (mock.patch.object(github, "_gh", side_effect=answers),
              mock.patch.object(github, "_run") as run,
              mock.patch.object(github.settings, "load", return_value=config)):
            github.prepare_approval({"repo": "demo app", "number": 7, **args}, "", prepared.append)
        run.assert_not_called()  # The model can only prepare an approval.
        return prepared[0]

    def test_an_approval_is_only_prepared_and_shows_what_matters(self):
        approval = self.prepare_approval([self.PULL, {"login": "me"}],
                                         concerns="The login test is missing.")
        for part in ("Approve demo-app #7 as you?", "Fix login", "1 failed", "NOT read all",
                     "The login test is missing."):
            self.assertIn(part, approval.summary())
        self.assertEqual(approval.verb, "Approve")

    def test_an_approval_has_no_comment_and_is_for_the_shown_version(self):
        approval = self.prepare_approval([self.PULL, {"login": "me"}], concerns="A worry.")
        with (mock.patch.object(github, "_gh", return_value={"state": "OPEN", "headRefOid": "abc"}),
              mock.patch.object(github, "_run", return_value='{"state": "APPROVED"}') as run):
            approval.send()
        self.assertIn("repos/example/demo-app/pulls/7/reviews", run.call_args.args)
        self.assertEqual(json.loads(run.call_args.kwargs["data"]),
                         {"commit_id": "abc", "event": "APPROVE"})

    def test_a_changed_pull_request_is_not_approved(self):
        approval = self.prepare_approval([self.PULL, {"login": "me"}])
        for now in ({"state": "OPEN", "headRefOid": "new"}, {"state": "MERGED", "headRefOid": "abc"}):
            with (self.subTest(now), mock.patch.object(github, "_gh", return_value=now),
                  mock.patch.object(github, "_run") as run):
                with self.assertRaises(SendError):
                    approval.send()
                run.assert_not_called()

    def test_own_pull_requests_cannot_be_approved(self):
        with self.assertRaisesRegex(github.GitHubError, "own"):
            self.prepare_approval([self.PULL, {"login": "jdoe1"}])

    def test_only_code_read_completely_counts_as_read(self):
        github._code.clear()
        code = "+ some code\n" * 8_000
        with (mock.patch.object(github, "_head", return_value="abc"),
              mock.patch.object(github, "_run", return_value=code)):
            parts = [github._diff("r", 7, 1)]
            total = len(github._code[("r", 7)][1])
            self.assertGreater(total, 2)
            for number in range(total, 1, -1):  # Any order is fine.
                self.assertFalse(github._was_read("r", 7, "abc"))
                parts.insert(1, github._diff("r", 7, number))
            self.assertTrue(github._was_read("r", 7, "abc"))
            self.assertFalse(github._was_read("r", 7, "newer"))
        self.assertEqual("".join(p.split("]\n", 1)[1] for p in parts), code)

    def test_a_command_is_only_prepared_and_shown_exactly(self):
        prepared = []
        with mock.patch.object(commands.subprocess, "Popen") as popen:
            commands.prepare({"command": "Remove-Item a.txt", "folder": str(self.root),
                              "why": "To clean up"}, "", prepared.append)
        popen.assert_not_called()
        self.assertIn("Remove-Item a.txt\n", prepared[0].summary())
        self.assertIn("Careful", prepared[0].summary())
        self.assertEqual(prepared[0].command, ("Remove-Item a.txt", str(self.root)))
        commands.prepare({"command": "Get-ChildItem", "folder": str(self.root)}, "", prepared.append)
        self.assertNotIn("Careful", prepared[1].summary())

    def test_tricky_commands_are_refused(self):
        for command in ("", "x" * 4000, "echo a\u202eb", "echo a\rrm b", "echo \u200b"):
            with self.subTest(repr(command)[:30]), self.assertRaises(SendError):
                commands.prepare({"command": command, "folder": str(self.root)}, "", self.fail)
        with self.assertRaises(SendError):
            commands.prepare({"command": "dir", "folder": r"\\server\x"}, "", self.fail)

    def test_the_terminal_is_offered_only_when_it_is_on(self):
        def names(**options):
            return {t.name for t in actions.as_tools(lambda n: None, lambda: False, **options)}

        self.assertNotIn("run_command", names())
        self.assertIn("run_command", names(terminal=True))

    def test_only_pictures_can_be_shown(self):
        self.assertIn("(picture:", actions.show_picture({"path": self.file("a.png")}))
        for name in ("a.txt", ".ssh/a.png"):
            with self.subTest(name), self.assertRaises(ActionError):
                actions.show_picture({"path": self.file(name)})

    # --- tasks ---

    def change(self, *changes):
        """Prepare changes to a task list in a temporary folder."""
        prepared = []
        tasks.prepare({"changes": list(changes)}, "", prepared.append)
        return prepared[0]

    def use_own_tasks(self):
        store = tasks.Tasks(self.root)
        patch = mock.patch.object(tasks, "store", store)
        patch.start()
        self.addCleanup(patch.stop)
        return store

    REPORT = {"title": "Finish the report", "quarter": "Q1", "year": 2027, "priority": "P1"}

    def test_a_task_is_saved_only_after_a_yes(self):
        store = self.use_own_tasks()
        change = self.change(self.REPORT)
        self.assertEqual(store.load(), [])
        for part in ("Add this task?", "Finish the report", "Q1 2027, P1, Not started"):
            self.assertIn(part, change.summary())
        change.send()
        self.assertEqual(tasks.Tasks(self.root).load()[0]["status"], "Not started")

    def test_marking_a_task_as_completed_asks_first(self):
        store = self.use_own_tasks()
        self.change(self.REPORT).send()
        change = self.change({"id": 1, "status": "completed", "update": "Sent to the team"})
        self.assertIn("Do you want to mark this task as completed?", change.summary())
        self.assertEqual(store.load()[0]["status"], "Not started")
        change.send()
        task = store.load()[0]
        self.assertEqual(task["status"], "Completed")
        self.assertTrue(task["completed"])
        self.assertIn("Sent to the team", tasks.look({"quarter": "Q1", "status": "Completed"}))
        self.assertIn("No tasks match", tasks.look({"quarter": "Q2"}))
        self.assertIn("1 of 1 completed", store.table())

    def test_incomplete_or_wrong_tasks_are_not_accepted(self):
        self.use_own_tasks()
        for bad in ({"title": "No quarter", "priority": "P1"}, {**self.REPORT, "priority": "P7"},
                    {**self.REPORT, "status": "Maybe"}, {"id": 9, "status": "Completed"}):
            with self.subTest(bad), self.assertRaises(SendError):
                self.change(bad)

    def test_tasks_are_never_lost(self):
        store = self.use_own_tasks()
        self.change(self.REPORT).send()
        memory = Memory(self.root)
        memory.add("a question", "ANSWER", "")
        memory.clear()
        self.assertEqual(len(store.load()), 1)  # Clearing the memory keeps them.
        self.change({**self.REPORT, "title": "Second"}).send()
        self.assertEqual(len(list((self.root / "task backups").iterdir())), 1)
        store.path.write_text("{broken", "utf-8")
        with self.assertRaises(SendError):
            self.change(self.REPORT)
        self.assertEqual(store.path.read_text("utf-8"), "{broken")  # Not overwritten.

    def test_remarks_are_shown_with_the_question(self):
        self.use_own_tasks()
        prepared = []
        tasks.prepare({"changes": [self.REPORT], "remarks": "High became P1."}, "", prepared.append)
        self.assertIn("High became P1.", prepared[0].summary())

    def test_the_same_task_is_not_saved_twice(self):
        store = self.use_own_tasks()
        self.change(self.REPORT).send()
        again = {**self.REPORT, "title": "finish  the REPORT"}
        with self.assertRaisesRegex(SendError, "already saved"):
            self.change(again)
        change = self.change(again, {**self.REPORT, "title": "Another"})
        self.assertIn("1 left out", change.summary())
        change.send()
        self.assertEqual([t["title"] for t in store.load()], ["Finish the report", "Another"])

    def test_excel_rows_of_one_person_are_found(self):
        book = Workbook()
        sheet = book.active
        sheet.title = "Plan"
        for row in (["Owner", "Task", "Quarter", "Due"],
                    ["Doe, Jane", "Write guide", "Q1", datetime(2027, 1, 31)],
                    [None, "Test guide", "Q2", None], ["Smith, John", "Fix door", "Q1", 5.0],
                    *[["Smith, John", f"Other {n}", "Q1", None] for n in range(5)]):
            sheet.append(row)
        sheet.merge_cells("A2:A3")  # One name for two tasks.
        book.create_sheet("Empty")
        path = self.root / "plan.xlsx"
        book.save(path)
        everything = actions.read_file({"path": str(path)})
        self.assertIn("2: Doe, Jane | Write guide | Q1 | 2027-01-31", everything)
        self.assertIn("3: Doe, Jane | Test guide | Q2", everything)
        self.assertIn("Other 4", everything)
        mine = actions.read_file({"path": str(path), "containing": "Jane Doe"})
        self.assertIn("Test guide", mine)
        self.assertNotIn("Other 4", mine)
        (self.root / "bad.xlsx").write_text("not excel", "utf-8")
        with self.assertRaisesRegex(ActionError, "password"):
            actions.read_file({"path": str(self.root / "bad.xlsx")})

    def plan(self):
        book = Workbook()
        sheet = book.active
        sheet.title = "Plan"
        sheet.append(["Name", "Timeline", "Status", "Priority", "Engineer", "Comments",
                      *[f"Feature{n}" for n in range(7, 300)]])
        sheet.append(["Write guide", "Q1 2027", None, "P1", "Jane/John", None, "P1"])
        sheet.append(["Fix door", "Q1 2027", None, "P2", "John"])
        path = self.root / "plan.xlsx"
        book.save(path)
        return str(path)

    def test_filler_columns_are_not_read_and_a_first_name_is_enough(self):
        text = actions.read_file({"path": self.plan(), "containing": "Jane Doe"})
        self.assertIn("2: Write guide | Q1 2027 |  | P1 | Jane/John", text)
        self.assertNotIn("Feature", text)
        self.assertIn("any word", text)

    def test_an_excel_change_is_only_prepared(self):
        path, prepared = self.plan(), []
        with mock.patch.object(excel, "write") as write:
            excel.prepare({"path": path, "changes": [
                {"sheet": "plan", "row": 2, "values": {"status": "Done"}},
                {"sheet": "Plan", "row": 3, "values": {"Status": "Done"}},
                {"sheet": "Plan", "values": {"Name": "New one", "Engineer": "Jane"}},
            ]}, "Jane Doe", prepared.append)
            write.assert_not_called()
            shown = prepared[0].summary()
            for part in ("Save these 3 changes in plan.xlsx?", "row 2: Write guide",
                         "status: (empty) \u2192 Done", "new row: New one",
                         "Row 3 does not mention your name."):
                self.assertIn(part, shown)
            self.assertNotIn("Row 2 does not", shown)
            prepared[0].send()
        edits = write.call_args.args[1]
        self.assertEqual([(e[1], e[3]) for e in edits],
                         [(2, {3: "Done"}), (3, {3: "Done"}), (4, {1: "New one", 5: "Jane"})])

    def test_wrong_excel_changes_are_refused(self):
        path = self.plan()
        for change in ({"sheet": "Other", "row": 2, "values": {"Status": "x"}},
                       {"sheet": "Plan", "row": 1, "values": {"Status": "x"}},
                       {"sheet": "Plan", "row": 90, "values": {"Status": "x"}},
                       {"sheet": "Plan", "row": 2, "values": {"Mood": "x"}},
                       {"sheet": "Plan", "values": {"Status": "x"}},
                       {"sheet": "Plan", "values": {"Name": "fix DOOR"}}):
            with self.subTest(change), self.assertRaises(SendError):
                excel.prepare({"path": path, "changes": [change]}, "Jane", self.fail)

    def test_one_yes_can_save_the_plan_and_the_task_list(self):
        order = []
        plan = Outgoing("Excel", "plan.xlsx", "row 2", lambda: order.append("excel"))
        own = Outgoing("Tasks", "your tasks", "task 1", lambda: order.append("tasks"))
        both = together(own, plan)
        self.assertIn("row 2", both.summary())
        self.assertIn("task 1", both.summary())
        both.send()
        self.assertEqual(order, ["excel", "tasks"])
        self.assertIsNone(together(plan, Outgoing("Teams", "Jane", "hi", lambda: None)))
        plan.send = mock.Mock(side_effect=SendError("Locked"))
        with self.assertRaises(SendError):
            together(plan, own).send()
        self.assertEqual(order, ["excel", "tasks"])  # The list stays as it was.

    def test_an_outdated_change_is_not_saved(self):
        store = self.use_own_tasks()
        self.change(self.REPORT).send()
        old = self.change({"id": 1, "priority": "P3"})
        self.change({"id": 1, "status": "In progress"}).send()
        with self.assertRaises(SendError):
            old.send()
        self.assertEqual(store.load()[0]["priority"], "P1")

    def test_nothing_runs_after_the_user_cancels(self):
        started = []
        tools = {t.name: t for t in actions.as_tools(started.append, lambda: True)}
        self.assertIn("cancelled", tools["play_music"].execute({"song": "x"}))
        self.assertEqual(started, [])
        self.startfile.assert_not_called()


if __name__ == "__main__":
    unittest.main()
