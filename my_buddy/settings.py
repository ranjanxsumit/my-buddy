"""User settings, kept in config.json in the project folder."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

APP_NAME = "My Buddy"
ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.json"


@dataclass
class Settings:
    name: str = ""
    greeting: str = "What can I help you with today, {name}?"
    shortcut: str = "Alt+Space"
    model: str = "Claude Opus 5.5"
    effort: str = "high"
    voice_model: str = "base.en"
    voice_auto_send: bool = True
    open_with: str = "voice"  # or "text"
    silence_seconds: float = 2.0
    start_with_windows: bool = True
    remember: bool = True
    actions: bool = True  # Open apps and files, read files, control music.
    terminal: bool = False  # Offer to run commands. Each one still needs a yes.
    # Repos Buddy may read through the gh tool, as "owner/name".
    github_repos: list[str] = field(default_factory=list)
    # In these apps plain Enter sends the message, so new lines use Shift+Enter.
    chat_apps: list[str] = field(
        default_factory=lambda: [
            "teams", "slack", "discord", "whatsapp", "telegram",
            "claude", "chatgpt", "copilot", "cursor",
        ]
    )

    @property
    def greeting_text(self) -> str:
        if not self.name:
            return "What can I help you with today?"
        return self.greeting.replace("{name}", self.name)

    def save(self) -> None:
        text = json.dumps(asdict(self), indent=2, ensure_ascii=False)
        CONFIG_PATH.write_text(text + "\n", encoding="utf-8")


def load() -> Settings:
    """Read config.json. Raises ValueError with a readable message if it is broken."""
    if not CONFIG_PATH.exists():
        return Settings()
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as error:
        raise ValueError(f"config.json is not valid JSON (line {error.lineno}).") from error
    if not isinstance(data, dict):
        raise ValueError("config.json must contain a JSON object.")
    known = Settings.__dataclass_fields__
    return Settings(**{key: value for key, value in data.items() if key in known})
