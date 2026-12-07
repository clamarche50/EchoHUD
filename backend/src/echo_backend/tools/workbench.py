from collections.abc import Callable
from pathlib import Path

from echo_backend.agent.memory import Notes
from echo_backend.config import Config
from echo_backend.protocol import CardEvent
from echo_backend.task_work import TaskWork
from echo_backend.tools.cards import Cards
from echo_backend.tools.desktop import Desktop
from echo_backend.tools.file_tasks import FileTasks
from echo_backend.tools.meetings import Meetings
from echo_backend.tools.projects import Projects
from echo_backend.tools.reminders import Reminders


class Workbench:
    def __init__(
        self,
        config: Config,
        data: Path,
        publish: Callable[[CardEvent], None],
        *,
        reminders: Reminders | None = None,
        reminder_directory: Path | None = None,
    ) -> None:
        self.cards = Cards(publish)
        self.reminders = reminders or Reminders(reminder_directory or data, self.cards)
        self.reminders.cards = self.cards
        self.desktop = Desktop(config, self.cards, data)
        self.files = FileTasks(self.cards, data)
        self.documents = TaskWork(data, self.cards, config)
        self.projects = Projects(config, self.cards, self.desktop)
        self.meetings = Meetings(self.cards, Notes(data))
