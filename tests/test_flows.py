"""Tests the app's logic with a fake model, fake screen and fake keyboard.

Safe to run at any time: no window is shown, no key is pressed, nothing is sent.
    python -m unittest discover tests
"""

import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image  # noqa: E402
from PySide6.QtCore import QBuffer, QByteArray, QIODevice  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from my_buddy import app as app_module  # noqa: E402
from my_buddy import bar as bar_module  # noqa: E402
from my_buddy import screen  # noqa: E402
from my_buddy.agent import NoteFilter, pick_model  # noqa: E402
from my_buddy.memory import Memory  # noqa: E402
from my_buddy.notes import Notes  # noqa: E402
from my_buddy.outgoing import Outgoing  # noqa: E402
from my_buddy.settings import Settings  # noqa: E402
from my_buddy.voice import PauseDetector, VoiceError  # noqa: E402

qt = QApplication.instance() or QApplication([])
USER_WINDOW, OTHER_WINDOW = 111, 222


class FakeAgent:
    kind, reply, delay, error = "ANSWER", [], 0.0, None

    def __init__(self, settings):
        self.stopped = threading.Event()
        self.asked = []

    def ask(self, key, text, context, image, on_kind, on_text, memory=""):
        self.stopped.clear()
        self.asked.append({"text": text, "context": context, "image": image, "memory": memory})
        if self.error:
            raise self.error
        on_kind(self.kind)
        for piece in self.reply:
            if self.stopped.is_set():
                return
            on_text(piece)
            time.sleep(self.delay)

    def cancel(self):
        self.stopped.set()

    def warm_up(self): ...
    def end_conversation(self): ...
    def close(self): ...


class Flows(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        config = Path(folder.name) / "config.json"
        self.front, self.typed = USER_WINDOW, ""
        self.target = screen.Target(USER_WINDOW, "Mail", "MAIL", True)

        def type_text(text, target, stopped):
            for char in text:
                if stopped():
                    return
                if self.front != target.hwnd:
                    raise screen.FocusLost
                self.typed += char
                time.sleep(0.001)

        for patch in (
            mock.patch.object(app_module, "BuddyAgent", FakeAgent),
            mock.patch.object(app_module, "Memory", lambda: Memory(Path(folder.name))),
            mock.patch.object(app_module, "CONFIG_PATH", config),
            mock.patch.object(app_module.notes, "store", Notes(Path(folder.name))),
            mock.patch("my_buddy.settings.CONFIG_PATH", config),
            mock.patch.object(app_module.sign_in, "load_key", lambda: "key"),
            mock.patch.object(app_module.sign_in, "forget_key", mock.Mock()),
            mock.patch.object(app_module.windows.Hotkeys, "register", lambda *a: True),
            mock.patch.object(screen, "find_target", lambda apps: self.target),
            mock.patch.object(screen, "capture", lambda hwnd: Image.new("RGB", (80, 50))),
            mock.patch.object(screen, "foreground", lambda: self.front),
            mock.patch.object(screen, "activate", lambda hwnd: self.front == hwnd),
            mock.patch.object(screen, "type_text", type_text),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        FakeAgent.error, FakeAgent.delay = None, 0.0
        self.buddy = app_module.Buddy(qt, Settings(name="Sam", open_with="text"))
        self.addCleanup(self.buddy.quit)

    def wait(self, condition, seconds=5):
        end = time.time() + seconds
        while time.time() < end:
            qt.processEvents()
            if condition():
                return
            time.sleep(0.005)
        self.fail("Timed out")

    def ask(self, text, kind, reply, delay=0.0):
        FakeAgent.kind, FakeAgent.reply, FakeAgent.delay = kind, reply, delay
        if not self.buddy.bar.isVisible():
            self.buddy.open()
        self.buddy.submit(text)

    def idle(self):
        return not self.buddy.busy and self.buddy.typing is None

    def test_write_goes_into_the_text_box(self):
        self.ask("reply yes", "WRITE", ["Hi,\n", "yes."])
        self.wait(lambda: self.typed == "Hi,\nyes." and self.idle())
        self.assertFalse(self.buddy.bar.isVisible())

    def test_explain_is_never_typed(self):
        self.ask("explain", "ANSWER", ["It is ", "a test."])
        self.wait(self.idle)
        self.assertEqual(self.typed, "")
        self.assertIn("It is a test.", self.buddy.bar.answer.toPlainText())

    def test_follow_up_sends_no_second_screenshot(self):
        self.ask("explain", "ANSWER", ["One."])
        self.wait(self.idle)
        self.ask("more", "ANSWER", ["Two."])
        self.wait(self.idle)
        first, second = self.buddy.agent.asked
        self.assertTrue(first["image"])
        self.assertIsNone(second["image"])

    def test_no_text_box_shows_text_to_copy(self):
        self.target = screen.Target(USER_WINDOW, "", "x", False, "No text box.")
        self.ask("write hello", "WRITE", ["Hello"])
        self.wait(self.idle)
        self.assertEqual(self.typed, "")
        self.assertEqual(self.buddy.bar.note.text(), "No text box.")

    def test_escape_stops_typing(self):
        self.ask("long", "WRITE", ["word "] * 200, delay=0.005)
        self.wait(lambda: len(self.typed) > 20)
        self.buddy.escape()
        self.wait(lambda: self.buddy.typing is None)
        length = len(self.typed)
        self.assertLess(length, 1000)
        time.sleep(0.1)
        qt.processEvents()
        self.assertEqual(len(self.typed), length)

    def test_switching_window_stops_and_offers_full_text(self):
        self.ask("long", "WRITE", ["word "] * 60, delay=0.005)
        self.wait(lambda: len(self.typed) > 20)
        self.front = OTHER_WINDOW
        self.wait(self.buddy.bar.isVisible)
        self.assertLess(len(self.typed), 300)
        self.assertEqual(self.buddy.bar._text, "word " * 60)

    def test_expired_sign_in_offers_sign_in(self):
        FakeAgent.error = app_module.BuddyError("Expired", needs_sign_in=True)
        self.ask("hi", "ANSWER", [])
        self.wait(self.idle)
        self.assertTrue(self.buddy.bar.sign_in_button.isVisibleTo(self.buddy.bar))

    def test_closing_early_ignores_the_late_reply(self):
        self.ask("explain", "ANSWER", ["a"] * 50, delay=0.005)
        self.buddy.close()
        time.sleep(0.2)
        qt.processEvents()
        self.assertFalse(self.buddy.bar.isVisible())

    def test_past_questions_are_remembered(self):
        self.ask("reply that Monday works", "ANSWER", ["ok"])
        self.wait(self.idle)
        self.buddy.close()
        self.ask("again", "ANSWER", ["ok"])
        self.wait(self.idle)
        self.assertIn("Monday works", self.buddy.agent.asked[-1]["memory"])

    def test_speech_is_sent_without_pressing_enter(self):
        FakeAgent.kind, FakeAgent.reply = "WRITE", ["weather tomorrow"]
        self.buddy.open()
        self.buddy.on_heard(self.buddy.turn, "weather tomorrow")
        self.wait(lambda: self.typed == "weather tomorrow" and self.idle())

    def test_mic_shows_that_it_is_listening(self):
        self.buddy.voice = mock.Mock(level=0.6)
        self.buddy.open()
        bar = self.buddy.bar
        bar.mic.pressed.emit()
        self.assertTrue(bar.wave.isVisible() and bar.mic.isChecked())
        self.wait(lambda: bar.face.level == 0.6)
        bar.mic.released.emit()  # A short click keeps it listening.
        self.assertTrue(self.buddy.recording and bar.wave.isVisible())
        self.buddy.voice.transcribe.return_value = ""
        bar.mic.pressed.emit()
        bar.mic.released.emit()
        self.assertFalse(self.buddy.recording or bar.wave.isVisible() or bar.mic.isChecked())
        self.wait(lambda: not self.buddy.transcribing)

    def click_mic(self, words, level):
        FakeAgent.kind, FakeAgent.reply, FakeAgent.delay = "ANSWER", ["ok"], 0
        self.buddy.settings.silence_seconds = 0.2
        self.buddy.voice = mock.Mock(level=level)
        self.buddy.voice.transcribe.return_value = words
        self.buddy.open()
        self.buddy.bar.mic.pressed.emit()
        self.buddy.bar.mic.released.emit()
        self.assertTrue(self.buddy.recording)

    def test_box_stops_listening_after_a_pause_like_the_ring(self):
        self.click_mic("explain my screen", level=0.7)
        self.wait(lambda: self.buddy.pause.heard_speech)
        self.assertTrue(self.buddy.recording)
        self.buddy.voice.level = 0.0
        self.wait(lambda: self.buddy.agent.asked and self.idle())
        self.assertEqual(self.buddy.agent.asked[-1]["text"], "explain my screen")

    def test_box_stops_listening_when_nobody_speaks(self):
        self.click_mic("", level=0.0)
        self.buddy.bar.input.setText("half a question")
        self.buddy.pause._give_up = 0.2
        self.wait(lambda: not self.buddy.recording and not self.buddy.transcribing)
        self.assertFalse(self.buddy.bar.wave.isVisible())
        self.assertTrue(self.buddy.bar.isVisible())
        self.assertEqual(self.buddy.bar.input.text(), "half a question")
        self.assertEqual(self.buddy.agent.asked, [])  # Typed text is not sent for you.

    def test_a_pause_does_not_end_it_while_the_mic_is_held(self):
        self.click_mic("", level=0.7)
        self.wait(lambda: self.buddy.pause.heard_speech)
        self.buddy.bar.mic.setDown(True)
        self.buddy.voice.level = 0.0
        self.settle()
        self.settle()
        self.assertTrue(self.buddy.recording)
        self.buddy.bar.mic.setDown(False)
        self.wait(lambda: not self.buddy.recording)

    def test_enter_sends_typed_text_while_listening(self):
        self.click_mic("", level=0.0)
        self.buddy.bar.input.setText("explain this")
        self.buddy.bar.input.returnPressed.emit()
        self.assertFalse(self.buddy.recording)
        self.wait(lambda: self.buddy.agent.asked and self.idle())
        self.assertEqual(self.buddy.agent.asked[-1]["text"], "explain this")

    def test_mic_works_again_after_writing(self):
        self.ask("reply yes", "WRITE", ["yes"])
        self.wait(lambda: self.typed == "yes" and self.idle())
        self.buddy.open()
        self.assertTrue(self.buddy.bar.mic.isEnabled())

    def test_a_reply_that_never_comes_does_not_block_buddy(self):
        release = threading.Event()
        self.addCleanup(release.set)
        with mock.patch.object(FakeAgent, "ask", lambda *a, **k: release.wait(20)):
            self.ask("explain", "ANSWER", [])
            self.assertTrue(self.buddy.reply_timer.isActive())
            self.buddy.reply_timer.timeout.emit()
        self.assertFalse(self.buddy.busy)
        self.assertTrue(self.buddy.bar.mic.isEnabled())
        self.ask("again", "ANSWER", ["Works."])
        self.wait(self.idle)
        self.assertIn("Works.", self.buddy.bar.answer.toPlainText())

    def listen(self, words):
        self.buddy.settings.open_with = "voice"
        self.buddy.settings.silence_seconds = 0.2
        self.buddy.voice = mock.Mock(level=0.7)
        self.buddy.voice.transcribe.return_value = words
        self.buddy.open()
        self.wait(lambda: self.buddy.recording)

    def test_ring_listens_and_sends_after_a_pause(self):
        FakeAgent.kind, FakeAgent.reply, FakeAgent.delay = "WRITE", ["sunny"], 0
        self.listen("weather tomorrow")
        self.assertTrue(self.buddy.orb.isVisible() and not self.buddy.bar.isVisible())
        self.wait(lambda: self.buddy.pause.heard_speech)
        self.assertTrue(self.buddy.recording)
        self.buddy.voice.level = 0.0
        self.wait(lambda: self.typed == "sunny" and self.idle())
        self.assertFalse(self.buddy.orb.isVisible())
        self.assertEqual(self.buddy.agent.asked[-1]["text"], "weather tomorrow")

    def test_ring_turns_into_the_answer(self):
        FakeAgent.kind, FakeAgent.reply, FakeAgent.delay = "ANSWER", ["A page."], 0
        self.listen("explain my screen")
        self.wait(lambda: self.buddy.pause.heard_speech)
        self.buddy.toggle()  # The shortcut sends straight away.
        self.wait(lambda: self.buddy.bar.isVisible() and self.idle())
        self.assertFalse(self.buddy.orb.isVisible())
        self.assertIn("A page.", self.buddy.bar.answer.toPlainText())

    def test_typing_turns_the_ring_into_the_bar(self):
        self.listen("")
        self.buddy.orb.typed.emit("h")
        self.assertEqual(self.buddy.bar.input.text(), "h")
        self.assertFalse(self.buddy.orb.isVisible() or self.buddy.recording)
        self.buddy.voice.stop.assert_called_once()

    def test_bar_opened_from_the_ring_stays_on_the_screen(self):
        # The bar once kept the height of the previous answer.
        self.ask("explain", "ANSWER", ["An earlier answer."])
        self.wait(self.idle)
        self.buddy.close()
        self.listen("")
        self.buddy.orb.typed.emit("h")
        bar, area = self.buddy.bar, self.buddy.area
        for _ in range(3):
            self.assertEqual(bar.height(), 70)
            self.assertEqual(bar.y(), area.y() + int(area.height() * 0.16))
            qt.processEvents()
        bar.start_answer()
        bar.add_text("A long answer.\n\n" * 60)
        qt.processEvents()
        self.assertTrue(area.contains(bar.geometry()))

    def test_spoken_words_move_to_the_bar_in_full(self):
        words = "please tell her that monday works " * 12 + "end"
        with mock.patch.object(FakeAgent, "ask", lambda *a, **k: time.sleep(0.3)):
            self.listen(words)
            self.wait(lambda: self.buddy.pause.heard_speech)
            self.buddy.toggle()
            self.wait(lambda: self.buddy.busy)
            bar, area = self.buddy.bar, self.buddy.area
            self.assertTrue(bar.isVisible() and not self.buddy.orb.isVisible())
            self.assertIn(words, bar.answer.toPlainText())
            self.assertLess(bar.y(), area.y() + area.height() // 4)
            qt.processEvents()
            self.assertEqual(bar.answer.verticalScrollBar().maximum(), 0)

    def test_ring_shows_everything_that_was_said(self):
        self.listen("")
        orb = self.buddy.orb
        for words in (3, 60, 300):  # 300 words is about two minutes of speech.
            text = "monday works " * (words // 2) + "end"
            orb.show_state(text, "thinking")
            qt.processEvents()
            self.assertEqual(orb.caption.text(), text)
            self.assertGreaterEqual(
                orb.caption.height(), orb.caption.heightForWidth(orb.caption.width())
            )
            self.assertTrue(self.buddy.area.contains(orb.geometry()))

    def test_closing_the_ring_turns_the_microphone_off(self):
        self.listen("")
        self.buddy.orb.dismissed.emit()
        self.buddy.voice.stop.assert_called_once()
        self.assertFalse(self.buddy.orb.isVisible() or self.buddy.listen_timer.isActive())

    def test_ring_without_a_microphone_offers_typing(self):
        self.buddy.settings.open_with = "voice"
        self.buddy.voice = mock.Mock(level=0.0)
        self.buddy.voice.start.side_effect = VoiceError("No microphone.")
        self.buddy.open()
        self.wait(self.buddy.bar.isVisible)
        self.assertIn("No microphone.", self.buddy.bar.answer.toPlainText())

    def test_pause_detector(self):
        def run(levels, silence=2.0):
            detector = PauseDetector(silence)
            for index, level in enumerate(levels):
                result = detector.feed(level, index * 0.05)
                if result:
                    return result, round(index * 0.05, 1)
            return "", None

        talk, gap = [0.6, 0.5, 0.05, 0.7] * 10, [0.03] * 30  # 2 s and 1.5 s
        self.assertEqual(run([0.03] * 200)[0], "nothing")
        result, at = run(talk + gap + talk + [0.03] * 100)
        self.assertEqual(result, "done")  # The 1.5 s gap did not end it.
        self.assertAlmostEqual(at, 7.5, delta=0.2)
        self.assertEqual(run([0.2] * 200)[0], "nothing")  # A steady fan is not speech.

    # --- working in the background ---

    def start_slow_task(self):
        self.gate = threading.Event()
        self.addCleanup(self.gate.set)

        def ask(agent, key, text, context, image, on_kind, on_text, memory=""):
            agent.on_action("github")
            self.gate.wait(10)
            on_kind("ANSWER")
            on_text("I reviewed it.")

        patch = mock.patch.object(FakeAgent, "ask", ask)
        patch.start()
        self.addCleanup(patch.stop)
        self.buddy.open()
        self.buddy.submit("review the pull request")
        self.wait(lambda: self.buddy.status == "Checking GitHub...")

    def test_work_goes_on_and_shows_while_the_user_is_elsewhere(self):
        self.start_slow_task()
        self.front = OTHER_WINDOW
        self.wait(lambda: not self.buddy.bar.isVisible())
        self.assertTrue(self.buddy.busy and self.buddy.pill.isVisible())
        self.assertIn("Checking GitHub", self.buddy.pill.label.text())
        self.gate.set()
        self.wait(self.idle)
        self.assertIn("I reviewed it.", self.buddy.bar.answer.toPlainText())
        self.front = 333  # Going on to yet another window does not take it away.
        self.settle()
        self.assertTrue(self.buddy.bar.isVisible())

    def test_the_shortcut_does_not_cancel_a_running_task(self):
        self.start_slow_task()
        turn = self.buddy.turn
        for visible in (False, True, False):
            self.buddy.toggle()
            self.assertEqual(self.buddy.bar.isVisible(), visible)
            self.assertTrue(self.buddy.busy)
        self.assertEqual(self.buddy.turn, turn)
        self.gate.set()
        self.wait(self.idle)
        self.assertIn("I reviewed it.", self.buddy.bar.answer.toPlainText())

    def test_an_answer_is_not_lost_when_leaving_while_it_is_written(self):
        self.ask("explain", "ANSWER", ["word "] * 60, delay=0.01)
        self.wait(lambda: len(self.buddy.draft) > 20)
        self.front = OTHER_WINDOW
        self.wait(self.idle)
        self.assertTrue(self.buddy.bar.isVisible())
        self.assertEqual(self.buddy.bar.answer.toPlainText().split(), ["word"] * 60)

    def test_a_confirmation_waits_and_the_mic_is_off_while_the_user_is_elsewhere(self):
        self.prepare_message()
        self.assertTrue(self.buddy.recording)
        self.front = OTHER_WINDOW
        self.wait(lambda: not self.buddy.bar.isVisible())
        self.assertFalse(self.buddy.recording)  # A "yes" in a call must not count.
        self.assertIn("Waiting", self.buddy.pill.label.text())
        self.buddy.toggle()
        self.assertIn("I am running late", self.buddy.bar.answer.toPlainText())
        self.assertTrue(self.buddy.recording)
        self.sent.assert_not_called()
        self.buddy.on_heard(self.buddy.turn, "yes")
        self.wait(lambda: self.sent.called)

    # --- commands: nothing may run without a clear yes ---

    def prepare_command(self, command="Write-Output hello"):
        self.command = mock.Mock(stopped=False)
        self.command.command = command

        def ask(agent, key, text, context, image, on_kind, on_text, memory=""):
            agent.asked.append({"text": text, "context": context, "memory": memory})
            if len(agent.asked) == 1:
                agent.on_message(Outgoing("PowerShell", "C:\\", command, lambda: None, verb="Run",
                                          question="Run this command?", if_not_sent="Not run",
                                          command=(command, "C:\\")))
                on_kind("ANSWER")
                on_text("I ran it.")  # Whatever the model claims must not matter.
            else:
                on_kind("ANSWER")
                on_text("It printed hello.")

        for patch in (mock.patch.object(FakeAgent, "ask", ask),
                      mock.patch.object(app_module, "Command", return_value=self.command)):
            patch.start()
            self.addCleanup(patch.stop)
        self.buddy.voice = mock.Mock(level=0.0)
        self.buddy.voice.transcribe.return_value = ""
        self.buddy.open()
        self.buddy.submit("print hello")
        self.wait(lambda: self.buddy.bar.send_button.isVisibleTo(self.buddy.bar))
        self.assertIn(command, self.buddy.bar.answer.toPlainText())
        self.command.start.assert_not_called()

    def test_a_command_runs_after_yes_and_is_explained(self):
        self.prepare_command()
        self.buddy.on_heard(self.buddy.turn, "Yes, run it.")
        self.command.start.assert_called_once()
        self.assertTrue(self.buddy.bar.stop_button.isVisibleTo(self.buddy.bar))
        output, done = self.command.start.call_args.args
        output("hello\r\n")
        self.wait(lambda: "hello" in self.buddy.bar.answer.toPlainText().splitlines()[-1])
        done(0)
        self.wait(lambda: self.idle() and not self.buddy.running)
        shown = self.buddy.bar.answer.toPlainText()
        self.assertIn("Write-Output hello", shown)
        self.assertIn("It printed hello.", shown)
        self.assertEqual(self.buddy.agent.asked[1]["text"], "hello\n")
        self.assertNotIn("Its output", self.buddy.memory.history_text())

    def test_a_command_does_not_run_without_a_clear_yes(self):
        for answer in ("No", "", "yes but not now"):
            with self.subTest(answer):
                self.prepare_command()
                self.buddy.on_heard(self.buddy.turn, answer)
                self.settle()
                self.command.start.assert_not_called()
                self.buddy.close()
                self.buddy.agent.asked.clear()

    def test_stop_and_escape_end_a_command(self):
        for button in (True, False):
            with self.subTest(button):
                self.prepare_command()
                self.buddy.on_heard(self.buddy.turn, "yes")
                _, done = self.command.start.call_args.args
                self.command.stopped = True
                if button:
                    self.buddy.bar.stop_button.click()
                else:
                    self.buddy.bar.dismissed.emit()
                self.command.stop.assert_called()
                done(1)
                self.settle()
                self.assertEqual(len(self.buddy.agent.asked), 1)  # Nothing is sent on.
                self.assertFalse(self.buddy.busy)
                self.buddy.close()
                self.buddy.agent.asked.clear()

    def test_a_command_goes_on_in_the_background(self):
        self.prepare_command()
        self.buddy.on_heard(self.buddy.turn, "yes")
        self.front = OTHER_WINDOW
        self.wait(lambda: not self.buddy.bar.isVisible())
        self.command.stop.assert_not_called()
        self.assertIn("Running the command", self.buddy.pill.label.text())
        self.command.start.call_args.args[1](0)
        self.wait(self.idle)
        self.assertIn("It printed hello.", self.buddy.bar.answer.toPlainText())

    # --- the large window ---

    def test_steps_are_listed_while_buddy_works(self):
        gate = threading.Event()
        self.addCleanup(gate.set)

        def ask(agent, key, text, context, image, on_kind, on_text, memory=""):
            agent.on_step(1, "Reading a.txt", "running")
            agent.on_step(1, "Reading a.txt", "done")
            agent.on_step(2, "Reading b.txt", "running")
            gate.wait(10)
            agent.on_step(2, "Reading b.txt", "failed")
            on_kind("ANSWER")
            on_text("Done reading.")

        with mock.patch.object(FakeAgent, "ask", ask):
            self.buddy.open()
            self.buddy.submit("read both")
            self.wait(lambda: self.buddy.status == "Reading b.txt...")
            shown = self.buddy.bar.answer.toPlainText()
            self.assertIn("\u2713  Reading a.txt", shown)
            self.assertIn("\u25cf  Reading b.txt", shown)
            gate.set()
            self.wait(self.idle)
        self.assertIn("Done reading.", self.buddy.bar.answer.toPlainText())
        self.assertIn("2 steps", self.buddy.bar.note.text())

    def test_only_rich_answers_use_the_large_window(self):
        self.ask("short", "ANSWER", ["It is **fine**."])
        self.wait(self.idle)
        self.assertEqual(self.buddy.bar.width(), 760 if self.buddy.area.width() == 800 else 764)
        self.assertFalse(self.buddy.bar._large)
        self.ask("table", "ANSWER", ["| a | b |\n|---|---|\n| 1 | 2 |\n\n", "```python\nx = 1\n```"])
        self.wait(self.idle)
        bar = self.buddy.bar
        self.assertTrue(bar._large and self.buddy.area.contains(bar.geometry()))
        self.assertIn("x = 1", bar.answer.toPlainText())
        bar.answer.copied.emit(0)
        self.assertEqual(QApplication.clipboard().text(), "x = 1\n")

    def test_a_diagram_appears_when_it_is_drawn(self):
        picture = QByteArray()
        buffer = QBuffer(picture)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        QImage(400, 300, QImage.Format.Format_RGB32).save(buffer, "PNG")
        with mock.patch.object(bar_module.diagram, "draw", return_value=bytes(picture)) as draw:
            self.ask("draw", "ANSWER", ["```mermaid\nflowchart TD\n a-->b\n```\n"])
            self.wait(lambda: "diagram:" in self.buddy.bar.answer.toHtml())
            draw.assert_called_once()
        with mock.patch.object(bar_module.diagram, "draw", return_value=None):
            self.ask("draw", "ANSWER", ["```mermaid\nbroken\n```\n"])
            self.wait(lambda: "could not be drawn" in self.buddy.bar.answer.toPlainText())
        self.assertIn("broken", self.buddy.bar.answer.toPlainText())

    def test_a_reply_cannot_bring_in_html_or_web_pictures(self):
        self.ask("x", "ANSWER", [
            "<img src='https://example.org/a.png'> ![b](https://example.org/b.png)\n\n",
            "![c](C:/secret.png) ![d](file:///C:/secret.png)\n\n```html\n<script>x</script>\n```",
        ])
        self.wait(self.idle)
        self.assertNotIn("<img", self.buddy.bar.answer.toHtml())
        self.assertIn("<script>x</script>", self.buddy.bar.answer.toPlainText())

    # --- messages: nothing may go out without a clear yes ---

    def prepare_message(self):
        """Ask for a message and stop where Buddy waits for the user's answer."""
        def ask(agent, key, text, context, image, on_kind, on_text, memory=""):
            agent.on_action("teams_message")
            agent.on_message(Outgoing("Teams", "Doe, Jane (JDOE)", "I am running late", self.sent))
            on_kind("ANSWER")
            on_text("Sent!")  # Whatever the model claims must not matter.

        self.sent = mock.Mock()
        self.buddy.voice = mock.Mock(level=0.0)
        self.buddy.voice.transcribe.return_value = ""
        with mock.patch.object(FakeAgent, "ask", ask):
            self.ask("message jane that i am running late", "ANSWER", [])
            self.wait(lambda: self.buddy.bar.send_button.isVisibleTo(self.buddy.bar))
        shown = self.buddy.bar.answer.toPlainText()
        self.assertIn("Doe, Jane (JDOE)", shown)
        self.assertIn("I am running late", shown)
        self.assertNotIn("Sent!", shown)
        self.sent.assert_not_called()

    def settle(self):
        end = time.time() + 0.3
        while time.time() < end:
            qt.processEvents()

    def test_saying_yes_sends_once(self):
        self.prepare_message()
        self.buddy.on_heard(self.buddy.turn, "Yes.")
        self.wait(lambda: self.sent.called)
        self.buddy.send_message()
        self.settle()
        self.sent.assert_called_once_with()

    def test_clicking_send_sends(self):
        self.prepare_message()
        self.buddy.bar.send_button.click()
        self.wait(lambda: self.sent.called)

    def test_no_escape_and_silence_do_not_send(self):
        for answer in ("No.", "escape", "silence", "Yes, but change it to ten minutes"):
            with self.subTest(answer):
                self.prepare_message()
                if answer == "escape":
                    self.buddy.bar.dismissed.emit()
                elif answer == "silence":
                    self.buddy.on_heard(self.buddy.turn, "")
                else:
                    self.buddy.on_heard(self.buddy.turn, answer)
                self.settle()
                self.sent.assert_not_called()
                self.buddy.close()
                self.assertIsNone(self.buddy.message)

    def test_only_clear_answers_count(self):
        for text in ("Yes.", "Yes, send it.", "OK", "Go ahead!", "yes buddy"):
            self.assertEqual(app_module.yes_or_no(text), "yes", text)
        for text in ("No", "Don\u2019t send it", "Cancel."):
            self.assertEqual(app_module.yes_or_no(text), "no", text)
        for text in ("", "Thank you.", "yesterday", "yes but not now", "you", "not yes"):
            self.assertEqual(app_module.yes_or_no(text), "", text)

    def test_opening_an_app_ends_with_a_short_label(self):
        def ask(agent, key, text, context, image, on_kind, on_text, memory=""):
            agent.on_action("open_app")
            on_kind("ANSWER")
            on_text("Opened **Spotify**.")

        with mock.patch.object(FakeAgent, "ask", ask):
            self.ask("open spotify", "ANSWER", [])
            self.wait(lambda: self.buddy.pill.label.text() == "Opened Spotify.")
        self.assertFalse(self.buddy.bar.isVisible())
        self.assertEqual(self.typed, "")

    def test_reading_a_file_shows_the_findings(self):
        def ask(agent, key, text, context, image, on_kind, on_text, memory=""):
            agent.on_action("read_file")
            on_kind("ANSWER")
            on_text("The file lists three tasks.")

        with mock.patch.object(FakeAgent, "ask", ask):
            self.ask("read my notes", "ANSWER", [])
            self.wait(self.idle)
        self.assertIn("three tasks", self.buddy.bar.answer.toPlainText())

    def test_bar_hides_when_switching_app(self):
        self.ask("explain", "ANSWER", ["An answer."])
        self.wait(self.idle)
        self.front = OTHER_WINDOW
        self.wait(lambda: not self.buddy.bar.isVisible())
        self.assertEqual(self.buddy.last_answer[0], "An answer.")

    def test_answer_still_arrives_after_switching_app(self):
        self.buddy.open()
        self.buddy.busy = True
        self.front = OTHER_WINDOW
        self.wait(lambda: not self.buddy.bar.isVisible())
        self.buddy.on_kind(self.buddy.turn, "ANSWER")
        self.buddy.on_text(self.buddy.turn, "Late answer.")
        self.buddy.on_done(self.buddy.turn)
        self.assertTrue(self.buddy.bar.isVisible())
        self.assertIn("Late answer.", self.buddy.bar.answer.toPlainText())

    def test_retry_after_an_error_keeps_the_screenshot(self):
        FakeAgent.error = app_module.BuddyError("Broken")
        self.ask("explain", "ANSWER", [])
        self.wait(self.idle)
        FakeAgent.error = None
        self.ask("explain", "ANSWER", ["ok"])
        self.wait(self.idle)
        self.assertTrue(self.buddy.agent.asked[-1]["image"])

    def test_model_version_must_match_exactly(self):
        models = [
            SimpleNamespace(id=i, display_name=n, parameters=[])
            for i, n in (
                ("claude-opus-5", "Claude Opus 5"), ("claude-opus-5-5", "Opus 5.5"),
                ("claude-opus-5-6", "Claude Opus 5.6"),
            )
        ]
        self.assertEqual(pick_model(models, "Claude Opus 5.5", "")["id"], "claude-opus-5-5")
        self.assertEqual(pick_model(models, "Claude Opus 5", "")["id"], "claude-opus-5")
        with self.assertRaises(app_module.BuddyError):
            pick_model(models, "Claude Opus 5.7", "")

    def test_old_hints_are_found(self):
        memory = self.buddy.memory
        memory.add("plan my kayak trip", "ANSWER", "")
        for number in range(40):
            memory.add(f"fix build {number}", "ANSWER", "")
        self.assertNotIn("kayak", memory.for_prompt("fix the build"))
        self.assertIn("kayak", memory.for_prompt("packing list for a kayak tour"))
        self.assertIn("kayak", memory.for_prompt("What do you know about me?"))
        self.assertIn("kayak", memory.for_prompt("what are my interests"))

    def learn(self, question, note, sources=()):
        def ask(agent, key, text, context, image, on_kind, on_text, memory=""):
            agent.asked.append({"text": text, "memory": memory})
            agent.sources = list(sources)
            on_kind("ANSWER")
            on_text(f"The long answer to: {text}")
            return note

        with mock.patch.object(FakeAgent, "ask", ask):
            self.ask(question, "ANSWER", [])
            self.wait(self.idle)
        self.buddy.close()
        return self.buddy.agent.asked[-1]["memory"]

    def test_an_answer_is_known_in_a_later_conversation(self):
        plan = Path(self.folder) / "garden plan.md"
        plan.write_text("the plan", "utf-8")
        self.learn("summarise our garden watering plan", "The garden plan has 4 phases.", [str(plan)])
        for number in range(30):  # Ten days of other questions.
            self.learn(f"song number {number}", f"Played song {number}.")
        sent = self.learn("do I have a watering plan ready for the Garden task", "Yes.")
        self.assertIn("The garden plan has 4 phases.", sent)
        self.assertIn(f"{plan} (unchanged since)", sent)
        self.assertNotIn("The long answer", sent)  # Only the short note is sent.
        self.assertLess(sent.count("- note"), 8)
        self.assertIn("The long answer to: summarise",
                      app_module.notes.store.recall({"note": 1}))
        os.utime(plan, (1, 1))
        self.assertIn("(CHANGED since)", self.learn("the garden plan", "x"))
        saved = (Path(self.folder) / "notes.bin").read_bytes()
        self.assertNotIn(b"phases", saved)  # It is encrypted.
        self.assertIn("4 phases", Notes(Path(self.folder)).text())

    def test_nothing_is_learned_when_memory_is_off(self):
        self.buddy.settings.remember = False
        self.learn("a question", "A note.")
        self.assertFalse((Path(self.folder) / "notes.bin").exists())

    def test_the_note_is_never_shown_or_typed(self):
        def run(pieces):
            part = NoteFilter()
            return "".join(map(part.feed, pieces)) + part.finish(), part.note.strip()

        self.assertEqual(run(["Hello.\n\n[[NO", "TE]] It ", "said hello."]),
                         ("Hello.", "It said hello."))
        self.assertEqual(run(list("Hi\n[[NOTE]]x")), ("Hi", "x"))
        for text in ("a [[b]] c\n", "x = a[", "list [N", "line\n\nline\n"):
            self.assertEqual(run(list(text)), (text, ""))

    def test_memory_can_be_turned_off(self):
        self.buddy.settings.remember = False
        self.ask("secret", "ANSWER", ["ok"])
        self.wait(self.idle)
        self.assertEqual(self.buddy.memory.history_text(), "")


if __name__ == "__main__":
    unittest.main()
