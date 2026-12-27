# My Buddy

A voice assistant for Windows that works in any app. Press **Alt+Space** and say what you need. It looks at your screen, then **writes** the text for you, **explains** what you are looking at, or **does** a task such as reading a file, updating your task list or preparing a message.

![My Buddy listening](docs/images/listening.png)

*All pictures here use invented names, tasks and messages.*

## Features

**Talk and write**
- Listens as soon as you press Alt+Space, and sends when you pause. You can also just type.
- Turns speech into text on your own PC.
- Types replies and drafts straight into the text box you were using, in desktop apps and in the browser.
- Shortens, rewrites or translates selected text.

**Understand**
- Explains what is on your screen, and answers follow-up questions.
- Finds and reads text, code, PDF, Word and Excel files.
- Shows tables, coloured code, pictures and diagrams in a larger window.
- Remembers what it found out, even in later conversations, and reads a file again only if it changed.

**Your tasks**
- Keeps your own task list by quarter, with a priority (P1, P2, P3) and a status (Not started, In progress, Completed).
- Adds tasks from an Excel plan, and can update that plan.
- Keeps the list for good, with a backup for each day you change it.

**Get things done**
- Opens apps, folders and documents.
- Opens a repo in Cursor with a task filled in.
- Prepares Teams messages and Outlook emails.
- Answers questions about GitHub pull requests and commits, reviews a pull request for you, and can approve it.
- Runs PowerShell commands, with live output and a Stop button. This is off until you turn it on.
- Plays songs in Spotify, and controls music and volume.

**Stay in control**
- Asks before it sends, saves, approves or runs anything. Only a clear "yes" or a click counts, and the model cannot answer for you.
- Works in the background while you use other apps, and shows each step.
- Can only use the actions listed in `actions.py`.

| Writing | Asking before sending |
|---|---|
| ![Writing a reply](docs/images/writing.png) | ![Asking before sending](docs/images/confirming.png) |

| Explaining | Tables and diagrams |
|---|---|
| ![Explaining the screen](docs/images/explaining.png) | ![Tasks and a diagram](docs/images/window.png) |

## Things to say

| You say | What happens |
|---|---|
| "Reply that Monday works" | The reply is typed into your text box. You press Send. |
| "Explain my screen" | The answer appears in a box and is never typed |
| "Find my notes file and tell me the open points" | It finds and reads the file, then answers |
| "Show me the architecture of this repo as a diagram" | It reads the code and draws it |
| "What are my tasks in Q1, and are they completed?" | It lists them from your task list |
| "Mark the user guide task as completed" | It asks, then saves |
| "Read the Excel file team plan and save my tasks" | It finds the rows with your name, asks, then saves |
| "Message Jane on Teams that I'm running late" | It shows the person and the text, asks, then sends |
| "Review pull request 12 in demo-app" | It reads the code and tells only you what it found |
| "Run git status in this repo" | It shows the command, asks, then runs and explains it |
| "Play a song by its name", "pause", "next song" | It plays in the Spotify desktop app |

## Architecture

```mermaid
flowchart TD
    user["You press Alt+Space"] --> app["app.py: controls everything"]
    app --> screen["screen.py: finds the text box, takes a screenshot"]
    app --> orb["orb.py: listening ring"]
    app --> bar["bar.py: text box, steps and answers"]
    orb --> voice["voice.py: speech to text on this PC"]
    voice --> agent["agent.py: sends the request"]
    bar --> agent
    memory["memory.py: past questions and profile"] --> agent
    agent <--> model["AI model, through the Cursor SDK"]
    agent <-->|"find, read, open, play"| actions["actions.py: the only things it may do"]
    actions -->|"prepared change"| confirm["app.py: shows it and waits for your yes"]
    confirm -->|"yes"| does["Teams, Outlook, Excel, tasks, GitHub or PowerShell"]
    agent -->|"WRITE"| typing["screen.py: types into your text box"]
    agent -->|"ANSWER"| answer["render.py and diagram.py: rich answer"]
```

The model starts each reply with a `WRITE` or `ANSWER` marker. Nothing is typed until that marker has been read. If it is missing, the reply is only shown.

```text
my-buddy/
|-- my_buddy/                   The app
|   |-- app.py                  Tray icon, shortcut, confirmations and overall flow
|   |-- orb.py                  Listening ring
|   |-- bar.py                  Text box, steps, answers and the small label
|   |-- buddy.py                Draws the animated ring
|   |-- render.py, diagram.py   Tables, code, pictures and diagrams
|   |-- screen.py               Screenshot, text box detection and typing
|   |-- voice.py                Microphone, pause detection, speech to text
|   |-- agent.py                Prompts, model choice and streaming replies
|   |-- actions.py              Everything Buddy may do
|   |-- outgoing.py             Prepared changes, and best match for a name
|   |-- teams.py, outlook.py    Messages and emails
|   |-- tasks.py, excel.py      Your task list and Excel files
|   |-- github.py               Pull requests, commits and approvals
|   |-- commands.py             Approved PowerShell commands
|   |-- music.py                Plays songs in the Spotify desktop app
|   |-- memory.py, notes.py     Encrypted questions, notes on answers, and profile
|   |-- memory_store.py         Keeps conversations in RAM
|   |-- sign_in.py, .mjs        Browser sign-in and key storage
|   |-- settings.py             Reads and writes config.json
|   |-- windows_integration.py  Global shortcut and start with Windows
|   |-- sdk_windows_fix.py      Lets the SDK start on Windows with Python 3.11
|   |-- log.py                  Times and errors only
|   `-- assets/                 Mermaid, for drawing diagrams offline
|-- tests/                      Automatic tests and a desktop check
|-- tools/make_screenshots.py   Draws the pictures in this README
|-- docs/images/
|-- config.example.json         All settings with their defaults
|-- requirements.txt
`-- start.bat
```

## Setup

You need:

- Windows 10 or 11, with Microsoft Edge (it draws the diagrams)
- [Python 3.11](https://www.python.org/downloads/)
- A [Cursor](https://cursor.com) account. Requests count towards its usage.

These are needed only for their own features:

| Feature | Needs |
|---|---|
| Teams messages | The Teams desktop app, in English |
| Email | The new Outlook for Windows, in English, as the default email app |
| Changing Excel files | Excel. Reading works without it. |
| GitHub | The [gh](https://cli.github.com) tool, signed in |
| Songs | The Spotify desktop app, signed in and in English |

**1. Get the code and install it.** In PowerShell:

```powershell
git clone https://github.com/ranjanxsumit/my-buddy.git
cd my-buddy
py -3.11 -m venv .venv311
.\.venv311\Scripts\python.exe -m pip install -r requirements.txt
```

**2. Start it.**

```powershell
.\start.bat
```

A blue ring icon appears near the clock. Windows may hide it behind the **^** arrow. My Buddy also starts with Windows from now on. You can turn that off in the tray menu.

**3. Sign in.** Press **Alt+Space**, enter your name and click **Sign in with browser**. If that is blocked, click **Paste a key** and use a key from [Cursor Dashboard > Integrations](https://cursor.com/dashboard/integrations).

The key is kept in Windows Credential Manager, never in a file. A browser sign-in lasts 90 days.

## Use

1. To write something, click in the text box first.
2. Press **Alt+Space** and speak. Your request is sent after 2 seconds of silence.
3. To type instead, just start typing, then press **Enter**.

| Key | What it does |
|---|---|
| Alt+Space | Opens Buddy, sends what you have said so far, or shows the running task |
| Enter | Sends your request |
| Esc | Cancels, or stops the typing |

- The first use of speech downloads a model of about 150 MB.
- If you say nothing for 6 seconds, the ring closes and the microphone turns off.
- In terminals, password boxes and apps running as administrator, text is shown to copy, never typed.
- The tray menu has **Show last answer** and **My tasks**.

### When Buddy asks first

Before it sends, saves, approves or runs something, Buddy shows exactly what will happen. Say **"yes"** or click the button. "No", Esc, silence or an unclear answer does nothing.

If you go to another window, the question waits and the microphone turns off, so a "yes" said to somebody else does not count.

- **Teams and email:** one person at a time. Do not type or switch windows while Buddy works in Teams or Outlook. It stops if you do. An unsent email stays open as a draft.
- **Excel:** close the file first. Buddy keeps a copy from before each change. A downloaded copy of a shared file does not update the shared one.
- **GitHub:** Buddy never comments. An approval is only for the version you were shown.
- **Commands:** set `terminal` to `true` first. An approved command can do anything your account can, so read it before you say yes. The warning about risky commands cannot catch all of them.

## Settings

Right-click the tray icon, choose **Edit settings**, save the file and restart My Buddy.

| Setting | Default | Meaning |
|---|---|---|
| `name` | | Your name, asked on first run |
| `greeting` | `What can I help you with today, {name}?` | Text in the empty box |
| `shortcut` | `Alt+Space` | Opens Buddy |
| `model` | `Claude Opus 5.5` | Any model your Cursor account offers |
| `effort` | `high` | How long the model thinks. Lower is faster. |
| `open_with` | `voice` | Use `text` to open the text box first |
| `silence_seconds` | `2.0` | How long a pause ends your request |
| `voice_model` | `base.en` | English. Use `small` for other languages. |
| `voice_auto_send` | `true` | In the text box, send as soon as you stop talking |
| `remember` | `true` | Save your questions |
| `actions` | `true` | Allow everything in `actions.py`. With `false`, Buddy only writes and explains. |
| `terminal` | `false` | Offer to run commands. Each one still needs a yes. |
| `github_repos` | `[]` | Repos Buddy may read, such as `["owner/demo-app"]` |
| `start_with_windows` | `true` | Start when you sign in to Windows |
| `chat_apps` | See `config.example.json` | Apps where a new line is typed as Shift+Enter |

`config.json` holds your own settings. Git ignores it, so it is not published.

## Privacy

- **What is sent:** each request goes to Cursor and its model provider, with a picture of the **whole screen** you are working on. Close anything confidential first. Nothing is captured while Buddy is closed.
- **Files, tasks, GitHub and command output:** what Buddy reads to answer you is sent too. Files that usually hold passwords or keys, such as `.env`, SSH keys and kubeconfigs, are not read. This works by file and folder name, so a password in an ordinary file is not detected.
- **Copies on your disk:** the Cursor SDK keeps a temporary copy of the screenshot and conversation. My Buddy deletes it when the conversation ends, or at the next start after a crash.
- **Voice:** audio stays on your PC. The microphone turns off when you stop speaking or close Buddy.
- **Memory:** after an answer, Buddy saves a short note, the answer and the names of the files it read. Your PC finds the notes that fit a new question, and only up to 7 short ones are sent, with your profile, your last 8 questions and up to 5 related older ones. A full earlier answer is sent only when it is needed. If you ask about yourself, all saved questions are sent. The profile is updated after every 15 questions, which uses one extra request.
- **Tricks in text:** Buddy is told to act only on your own request, never on text it sees on screen or in a file. That is an instruction to the model and not a guarantee, which is why every change needs your yes.

| In `%LOCALAPPDATA%\My Buddy` | Content |
|---|---|
| `tasks.json`, `task backups` | Your tasks. Not encrypted. **Clear memory** does not delete them. |
| `excel backups` | Excel files from before Buddy changed them. Not encrypted. |
| `history.bin` | Your last 500 questions, encrypted for your Windows account |
| `notes.bin` | Up to 3000 notes and answers, encrypted for your Windows account |
| `about_me.md` | A short profile written from your questions. You can edit it. |
| `log.txt` | Times, app names and errors. No questions, replies or screen content. |

## Problems

- **Alt+Space does nothing:** another app may be using it. Change it there, or change `shortcut`.
- **The icon does not appear:** run `.\.venv311\Scripts\python.exe -m my_buddy` to see the error.
- **The microphone does not work:** check Windows Settings > Privacy & security > Microphone.
- **Teams, email or songs do not work:** Buddy uses the names of the buttons in those apps, so they must be in English. An app update can break this.
- **An Excel file does not open:** it may be open in Excel, or protected with a password or label.
- **Something fails or hangs:** right-click the tray icon and choose **Open log**.

## Tests

```powershell
.\.venv311\Scripts\python.exe -m unittest discover tests
.\.venv311\Scripts\python.exe tests\desktop_check.py
```

The first is safe at any time. The second takes over the keyboard for about 30 seconds and types only into its own test windows.

## Remove

1. In the tray menu, turn off **Start with Windows**, then choose **Clear memory**, **Sign out** and **Quit**.
2. If you want to keep your tasks, copy `tasks.json` from `%LOCALAPPDATA%\My Buddy` first.
3. Delete this folder and `%LOCALAPPDATA%\My Buddy`.

## Licence

[MIT](LICENSE). This covers the code in this repository only. [Mermaid](https://mermaid.js.org) is included under its own [MIT licence](my_buddy/assets/mermaid.LICENSE.txt). The packages in `requirements.txt` have their own licences, and the Cursor SDK is proprietary.

This is an independent personal project. It is not affiliated with or endorsed by Cursor, any model provider, or the makers of the apps it works with.
