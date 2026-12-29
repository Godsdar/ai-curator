"""The only place where the texts of messages are made. Plain text: Telegram gets no markup."""

from datetime import datetime, timedelta

from app.notifications.models import Kind

PREVIEW = 200
# What notify() must be given for each kind. "path" is an address on the site: /courses/<id>.
FIELDS: dict[Kind, frozenset[str]] = {
    Kind.TEACHER_ANSWER: frozenset({"course", "question", "answer", "path"}),
    Kind.REVIEW_PUBLISHED: frozenset({"course", "assignment", "path"}),
    # due_at is ISO 8601 with an offset.
    Kind.DEADLINE_REMINDER: frozenset({"course", "assignment", "due_at", "path"}),
}


def shorten(text: str) -> str:
    """One line of a readable length."""
    line = " ".join(text.split())
    return line if len(line) <= PREVIEW else f"{line[: PREVIEW - 1].rstrip()}…"


def message_text(
    kind: Kind, payload: dict[str, str], *, site_url: str, now: datetime
) -> str | None:
    """Nothing if the message has come too late to be useful."""
    link = f"{site_url}{payload['path']}"
    course = f"Курс: {payload['course']}"
    match kind:
        case Kind.TEACHER_ANSWER:
            return (
                f"Преподаватель ответил на ваш вопрос.\n{course}\n\n"
                f"Вопрос: {payload['question']}\n\nОтвет: {payload['answer']}\n\n"
                f"Открыть на сайте: {link}"
            )
        case Kind.REVIEW_PUBLISHED:
            return (
                f"Работа «{payload['assignment']}» проверена.\n{course}\n\n"
                f"Оценка и комментарии на сайте: {link}"
            )
        case Kind.DEADLINE_REMINDER:
            left = datetime.fromisoformat(payload["due_at"]) - now
            if left <= timedelta(0):
                return None
            return (
                f"До срока сдачи работы «{payload['assignment']}» осталось {_length(left)}.\n"
                f"{course}\n\nСдать на сайте: {link}"
            )


def _length(left: timedelta) -> str:
    """Time left instead of a date: we do not know the time zone of the student."""
    hours = left // timedelta(hours=1)
    if hours < 1:
        return "меньше часа"
    return f"{hours} ч" if hours < 48 else f"{hours // 24} дн"
