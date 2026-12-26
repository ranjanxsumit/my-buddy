# My Buddy

A voice assistant for Windows that works in any app. Press **Alt+Space** and say what you need. It looks at your screen, then **writes** the text for you, **explains** what you are looking at, or **does** a task such as opening an app, reading a file or preparing a message.

![My Buddy listening](docs/images/listening.png)

*All pictures here use invented names and messages.*

## What it does

| You say | What happens |
|---|---|
| "Reply that Monday works" | The reply is typed straight into the text box you were using |
| "Make this shorter" | The selected text is replaced |
| "Explain my screen" | The answer appears in a box and is never typed |
| "What do you know about me?" | It answers from your past questions |
| "Find my notes file and tell me the open points" | It finds and reads the file, then answers |
| "Open Notepad" or "open my Downloads folder" | It opens |
| "Open this repo in Cursor and find out why the tests fail" | The repo opens in Cursor with the task filled in. You confirm it there. |
| "Message Jane on Teams that I'm running late" | It finds the closest match, shows the message and asks before sending |
| "Email Jane that the plan is ready" | It drafts the email in the new Outlook and asks before sending |
| "Play a song by its name", "pause", "next song" | It plays in the Spotify desktop app |

- Works in desktop apps and in the browser.
- Speech is turned into text on your own PC.
- When it writes in a text box, it never presses Send. You check the text and send it yourself.
- It can only use the actions listed in `actions.py`. It cannot run commands, or change or delete files.
- It sends a Teams message or email only after showing you the person and the exact text, and getting a clear "yes" or a click on **Send**. The model cannot confirm for you.

| Writing | Explaining |
|---|---|
| ![Writing a reply](docs/images/writing.png) | ![Explaining the screen](docs/images/explaining.png) |

**It asks before it sends:**

![Asking before sending](docs/images/confirming.png)

## Architecture

```mermaid
flowchart TD
    user["You press Alt+Space"] --> app["app.py: controls everything"]
    app --> screen["screen.py: finds the text box, takes a screenshot in memory"]
    app --> orb["orb.py: listening ring"]
    app --> bar["bar.py: text box and answers"]
    orb --> voice["voice.py: speech to text on this PC"]
    voice --> agent["agent.py: sends the request"]
    bar --> agent
    memory["memory.py: past questions and profile"] --> agent
    agent <--> model["AI model, through the Cursor SDK"]
    agent <-->|"find, read, open, play"| actions["actions.py: the only things it may do"]
    actions -->|"prepared message"| confirm["app.py: shows it and waits for your yes"]
    confirm -->|"yes"| send["teams.py or outlook.py: checks again, then sends"]
    agent -->|"WRITE"| typing["screen.py: types into your text box"]
    agent -->|"ANSWER"| answer["bar.py: shows the answer"]
```

The model starts each reply with a `WRITE` or `ANSWER` marker. Nothing is typed until that marker has been read. If it is missing, the reply is only shown.

```text
my-buddy/
|-- my_buddy/                   The app
|   |-- app.py                  Tray icon, shortcut and overall flow
|   |-- orb.py                  Listening ring
|   |-- bar.py                  Text box, answers and the "writing" label
|   |-- buddy.py                Draws the animated ring
|   |-- screen.py               Screenshot, text box detection and typing
|   |-- voice.py                Microphone, pause detection, speech to text
|   |-- agent.py                Prompts, model choice and streaming replies
|   |-- actions.py              Everything Buddy may do: find, read, open, play, prepare
|   |-- music.py                Plays songs in the Spotify desktop app
|   |-- outgoing.py             Prepared messages, and best match for a name
|   |-- teams.py, outlook.py    Teams messages and Outlook emails
|   |-- memory.py               Encrypted question history and profile
|   |-- memory_store.py         Keeps conversations in RAM only
|   |-- sign_in.py, .mjs        Browser sign-in and key storage
|   |-- settings.py             Reads and writes config.json
|   |-- windows_integration.py  Global shortcut and start with Windows
|   |-- sdk_windows_fix.py      Lets the SDK start on Windows with Python 3.11
|   `-- log.py                  Times and errors only
|-- tests/                      Automatic tests and a desktop check
|-- tools/make_screenshots.py   Draws the pictures in this README
|-- docs/images/
|-- config.example.json         All settings with their defaults
|-- requirements.txt
`-- start.bat
```

## Setup

You need:

- Windows 10 or 11
- [Python 3.11](https://www.python.org/downloads/)
- A [Cursor](https://cursor.com) account. Requests count towards its usage.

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
| Alt+Space | Opens Buddy, or sends what you have said so far |
| Enter | Sends your request |
| Esc | Cancels, or stops the typing |

- The first use of speech downloads a model of about 150 MB.
- If you say nothing for 6 seconds, the ring closes and the microphone turns off.
- Typing stops if you switch to another window. The full text is then shown for you to copy.
- In terminals, password boxes and apps running as administrator, text is always shown to copy, never typed.
- To see an answer again, right-click the tray icon and choose **Show last answer**.

### Teams and email

1. Say who and what: "Message Jane on Teams that I'm running late", or "Email Jane that the plan is ready".
2. Buddy finds the closest match and shows the person and the exact text. If someone else has the same name, it says so.
3. Say **"yes"** or click **Send**. "No", Esc, silence or an unclear answer sends nothing. An unsent email stays open as a draft.

Do not type or switch windows while Buddy works in Teams or Outlook. It stops if you do. Each message goes to one person.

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
| `actions` | `true` | Allow finding, reading and opening files, opening apps, music, Teams messages and email |
| `start_with_windows` | `true` | Start when you sign in to Windows |
| `chat_apps` | See `config.example.json` | Apps where a new line is typed as Shift+Enter |

## Privacy

- **Screenshots:** each request sends a picture of the **whole screen** you are working on to Cursor and its model provider. Close anything confidential first. Nothing is captured while Buddy is closed, and My Buddy never saves screenshots to disk.
- **Files:** when you ask about a file, its text goes to Cursor and its model provider. Files that usually hold passwords or keys, such as `.env`, SSH keys and kubeconfigs, are not read. This works by file and folder name, so a password in an ordinary file is not detected.
- **Actions:** Buddy is told to act only on your own request, never on text it sees on screen or in a file. Programs and scripts in folders are shown, not started.
- **Teams and email:** your message text and the directory entry of the person go to Cursor and its model provider. If nobody fits, the closest names go there too. Buddy uses the apps you are already signed in to and stores no password.
- **Voice:** the microphone turns on when you press Alt+Space and off when you stop speaking or close Buddy. Audio stays on your PC.
- **Memory:** your profile, your last 20 questions and up to 15 related older ones are sent with each new conversation. If you ask about yourself, all saved questions are sent. The profile is updated after every 15 questions, which uses one extra request. You can view, turn off or clear the memory in the tray menu.

| File in `%LOCALAPPDATA%\My Buddy` | Content |
|---|---|
| `history.bin` | Your last 500 questions, encrypted for your Windows account |
| `about_me.md` | A short profile written from your questions. You can edit it. |
| `log.txt` | Times, app names and errors. No questions, replies or screen content. |

## Problems

- **Alt+Space does nothing:** another app may be using it. Change it there, or change `shortcut`.
- **The icon does not appear:** run `.\.venv311\Scripts\python.exe -m my_buddy` to see the error.
- **The microphone does not work:** check Windows Settings > Privacy & security > Microphone.
- **Teams or email does not work:** you need the Teams desktop app and the new Outlook for Windows, set as the default email app. Both must be in English, because Buddy uses the names of their buttons. An app update can break this.
- **A song does not play:** Spotify must be installed, signed in and set to English, because Buddy uses the names of its buttons.
- **Something fails or hangs:** right-click the tray icon and choose **Open log**.

## Tests

```powershell
.\.venv311\Scripts\python.exe -m unittest discover tests
.\.venv311\Scripts\python.exe tests\desktop_check.py
```

The first is safe at any time. The second takes over the keyboard for about 30 seconds and types only into its own test windows.

## Remove

1. In the tray menu, turn off **Start with Windows**, then choose **Clear memory**, **Sign out** and **Quit**.
2. Delete this folder and `%LOCALAPPDATA%\My Buddy`.

## Licence

[MIT](LICENSE). This covers the code in this repository only. The packages in `requirements.txt` have their own licences, and the Cursor SDK is proprietary.

This is an independent personal project. It is not affiliated with or endorsed by Cursor, any model provider, or the makers of the apps it works with.
