"""One serial Context owner with queued Qt delivery and cooperative shutdown.

Public methods must be called on the GUI thread. Never terminate a running QThread;
retain this object until stopped, including while the application closes.
"""
from __future__ import annotations

from dataclasses import dataclass
from queue import Queue
from threading import Condition, Event

from PySide6.QtCore import QObject, QThread, Signal, Slot, Qt

from ..core.review import CAUTION, ReviewRow, decision_review
from .bridge import ReadOnlyContext, WritesBlocked
from .diagnostics import log

READ_OPERATIONS = ("scan", "report", "check_updates")
GAME_OPERATIONS = ("apply_game", "restore_game", "adopt_game", "update_component")
CONFIG_OPERATIONS = ("add_root", "remove_root", "add_game", "set_executable", "save_settings")
# Optional artwork integration. Every one is an explicit user action except local status reads.
SGDB_OPERATIONS = ("sgdb_status", "sgdb_save_key", "sgdb_accept_key", "sgdb_validate_key", "sgdb_clear_key", "sgdb_set_opt_in",
                   "sgdb_search", "sgdb_match", "sgdb_candidates", "sgdb_choose_art", "sgdb_fetch_missing")


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class Prompt:
    request_id: int
    prompt_id: int
    kind: str
    message: str
    options: tuple[str, ...] = ()
    review: object = None  # a core.review.PlanReview built on the worker, when there is one


@dataclass(frozen=True)
class Notice:
    request_id: int
    kind: str
    message: str
    done: int = 0
    total: int | None = None


@dataclass(frozen=True)
class Outcome:
    request_id: int
    status: str  # ok | cancelled | error | blocked
    report: object = None  # ScanReport or None
    error: str = ''


class _Thread(QThread):
    outcome = Signal(object)
    prompt = Signal(object)
    notice = Signal(object)

    def __init__(self, factory):
        super().__init__()
        self.factory = factory
        self.jobs = Queue()
        self.stopping = Event()
        self.condition = Condition()
        self.pending = None
        self.answer = None
        self.prompt_serial = 0

    def checkpoint(self):
        if not getattr(self, "committing", False) and (self.stopping.is_set() or self.cancelled.is_set()):
            raise Cancelled()

    def respond(self, prompt, answer):
        with self.condition:
            if self.pending != prompt:
                return False
            valid = (type(answer) is bool if prompt.kind == 'confirm' else
                     answer is None or (type(answer) is int and 0 <= answer < len(prompt.options)))
            if not valid:
                return False
            self.answer = answer
            self.pending = None
            self.condition.notify_all()
            return True

    def ask(self, kind, message, options=(), review=None):
        if self.stopping.is_set() or self.cancelled.is_set():
            raise Cancelled()
        self.checkpoint()
        with self.condition:
            self.prompt_serial += 1
            prompt = Prompt(self.request_id, self.prompt_serial, kind, str(message), tuple(map(str, options)),
                            review)
            self.pending = prompt
            self.prompt.emit(prompt)
            try:
                while self.pending is not None:
                    if self.stopping.is_set() or self.cancelled.is_set():
                        raise Cancelled()
                    self.checkpoint()
                    self.condition.wait(0.1)
                self.checkpoint()
                return self.answer
            finally:
                self.pending = None
                self.answer = None

    def confirm(self, message):
        return self.ask('confirm', message)

    def confirm_review(self, review, message):
        """The same explicit consent, with the typed summary of exactly what `message` describes."""
        return self.ask('confirm', message, review=review)

    def confirm_launcher_shutdown(self, message):
        message = str(message)
        review = decision_review(
            action="launcher", heading="Close and reopen the launcher?",
            sentence="The launcher is running and must be closed before its launch options can be written.",
            impact=message, state=CAUTION, state_label="Separate confirmation",
            confirm_label="Close and reopen launcher", technical=message,
            preserved=(ReviewRow("Games", "No game is started"),))
        return self.ask('confirm', message, review=review)

    def pick(self, prompt, options):
        return self.ask('pick', prompt, options)

    def log(self, message):
        self.checkpoint()
        log.info("Request %s: %s", self.request_id, message)
        self.notice.emit(Notice(self.request_id, 'log', str(message)))

    def warn(self, message):
        self.checkpoint()
        log.warning("Request %s: %s", self.request_id, message)
        self.notice.emit(Notice(self.request_id, 'warning', str(message)))

    def progress(self, label, done, total):
        self.checkpoint()
        self.notice.emit(Notice(self.request_id, 'progress', str(label), int(done), total))

    def run(self):
        adapter = None
        while True:
            job = self.jobs.get()
            if job is None:
                break
            self.request_id, operation, self.cancelled, request = job
            self.committing = False
            log.info("Request %s started: %s", self.request_id, operation)
            try:
                self.checkpoint()
                if operation not in (*READ_OPERATIONS, *CONFIG_OPERATIONS, *GAME_OPERATIONS, *SGDB_OPERATIONS):
                    raise WritesBlocked('All game writes and launch-option changes are disabled in this bridge')
                if adapter is None:
                    adapter = ReadOnlyContext(self.factory, self)
                result = getattr(adapter, operation)(self.checkpoint, request)
                self.checkpoint()
                outcome = Outcome(self.request_id, 'ok', result)
            except Cancelled:
                outcome = Outcome(self.request_id, 'cancelled')
            except WritesBlocked as exc:
                log.warning("Request %s blocked (%s): %s", self.request_id, operation, exc)
                outcome = Outcome(self.request_id, 'blocked', error=str(exc))
            except Exception as exc:
                log.exception("Request %s failed (%s)", self.request_id, operation)
                outcome = Outcome(self.request_id, 'error', error=f'{type(exc).__name__}: {exc}')
            if operation in GAME_OPERATIONS and getattr(outcome.report, "message", None):
                log.info("Request %s: %s", self.request_id, outcome.report.message)
            log.info("Request %s completed: %s", self.request_id, outcome.status)
            self.outcome.emit(outcome)
        # Release Context on its owning thread as well.
        adapter = None


class CoreWorker(QObject):
    completed = Signal(object)
    prompt = Signal(object)
    notice = Signal(object)
    stopped = Signal()

    def __init__(self, context_factory, parent=None):
        super().__init__(parent)
        self._thread = _Thread(context_factory)
        self._serial = 0
        self._requests = {}
        self._closing = False
        queued = Qt.ConnectionType.QueuedConnection
        self._thread.outcome.connect(self._complete, queued)
        self._thread.prompt.connect(self._prompt, queued)
        self._thread.notice.connect(self._notice, queued)
        self._thread.finished.connect(self.stopped, queued)
        self._thread.start()

    def submit(self, operation='scan', request=None):
        if self._closing:
            raise RuntimeError('worker is closing')
        self._serial += 1
        token = Event()
        self._requests[self._serial] = token
        self._thread.jobs.put((self._serial, operation, token, request))
        return self._serial

    def cancel(self, request_id):
        token = self._requests.get(request_id)
        if token is not None:
            token.set()
            with self._thread.condition:
                self._thread.condition.notify_all()

    def respond(self, prompt, answer):
        if self._closing or prompt.request_id not in self._requests:
            return False
        return self._thread.respond(prompt, answer)

    def close(self):
        """Nonblocking; wait for stopped before destroying the worker/application."""
        if not self._closing:
            self._closing = True
            self._thread.stopping.set()
            for request_id in tuple(self._requests):
                self.cancel(request_id)
            self._thread.jobs.put(None)

    def wait(self, timeout_ms=0):
        return self._thread.wait(timeout_ms)

    @Slot(object)
    def _complete(self, outcome):
        token = self._requests.pop(outcome.request_id, None)
        if token is not None and token.is_set() and outcome.status == 'ok' and not getattr(outcome.report, 'written', False):
            outcome = Outcome(outcome.request_id, 'cancelled')
        self.completed.emit(outcome)

    @Slot(object)
    def _prompt(self, prompt):
        token = self._requests.get(prompt.request_id)
        if not self._closing and token is not None and not token.is_set():
            self.prompt.emit(prompt)

    @Slot(object)
    def _notice(self, notice):
        token = self._requests.get(notice.request_id)
        if not self._closing and token is not None and not token.is_set():
            self.notice.emit(notice)
