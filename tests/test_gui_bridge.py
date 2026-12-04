from dataclasses import FrozenInstanceError
from pathlib import Path
from threading import get_ident, Event
from types import SimpleNamespace

import pytest

from xemfg.core.config import Config
from xemfg.core.models import Game, Source, CompatReport, Tier
from xemfg.gui.core_worker import CoreWorker


@pytest.fixture
def service(qtbot):
    workers = []
    def make(factory):
        worker = CoreWorker(factory)
        workers.append(worker)
        return worker
    yield make
    for worker in workers:
        worker.close()
        assert worker.wait(3000)


def context(ui, calls, hook=lambda ui: None):
    calls.append(get_ident())
    game = Game('fixture', 'Fixture', Source.PATH, Path('/fixture'))
    report = CompatReport(Tier.UNKNOWN, None, reasons=['Observed'], graphics_api=['Vulkan'])
    def library(**kwargs):
        calls.append(get_ident())
        assert kwargs == dict(refresh=True, snapshot=False)
        hook(ui)
        return SimpleNamespace(games=[game], errors=['fixture warning'])
    def compat(game):
        calls.append(get_ident())
        return report
    return SimpleNamespace(library=library, compat=compat, config=Config())


def collect(worker):
    outcomes = []
    worker.completed.connect(outcomes.append)
    return outcomes


def test_serial_ownership_immutable_queued(service, qtbot):
    calls = []
    worker = service(lambda ui: context(ui, calls))
    outcomes = collect(worker)
    delivered = []
    worker.completed.connect(lambda result: delivered.append(get_ident()))
    ids = [worker.submit(), worker.submit('report')]
    qtbot.waitUntil(lambda: len(outcomes) == 2)
    assert [o.request_id for o in outcomes] == ids
    assert all(o.status == 'ok' for o in outcomes)
    assert len(set(calls)) == 1 and calls[0] != get_ident()
    assert delivered == [get_ident(), get_ident()]
    report = outcomes[0].report
    assert report.errors == ('fixture warning',)
    assert report.snapshot.games[0].current is None
    with pytest.raises(FrozenInstanceError):
        report.snapshot.games[0].title = 'changed'


@pytest.mark.parametrize('operation', ['apply', 'install', 'uninstall', 'launch', 'set_proton_overrides'])
def test_writes_blocked_without_context(service, qtbot, operation, tmp_path):
    def forbidden(ui):
        (tmp_path / 'unexpected-write').write_text('bad')
        pytest.fail('must not construct Context')
    worker = service(forbidden)
    outcomes = collect(worker)
    worker.submit(operation)
    qtbot.waitUntil(lambda: bool(outcomes))
    assert outcomes[0].status == 'blocked'
    assert list(tmp_path.iterdir()) == []


def test_explicit_answers_stale_and_invalid(service, qtbot):
    answers, prompts = [], []
    def hook(ui):
        answers.append(ui.confirm('Proceed?'))
        answers.append(ui.pick('Choose', ['first', 'second']))
    worker = service(lambda ui: context(ui, [], hook))
    outcomes = collect(worker)
    worker.prompt.connect(prompts.append)
    worker.submit()
    qtbot.waitUntil(lambda: len(prompts) == 1)
    assert not outcomes and not answers
    assert not worker.respond(prompts[0], 1)
    assert worker.respond(prompts[0], False)
    qtbot.waitUntil(lambda: len(prompts) == 2)
    assert not worker.respond(prompts[0], True)
    assert not worker.respond(prompts[1], -1)
    assert worker.respond(prompts[1], 1)
    qtbot.waitUntil(lambda: bool(outcomes))
    assert answers == [False, 1]


@pytest.mark.parametrize('closing', [False, True])
def test_cancel_or_close_wakes_prompt(service, qtbot, closing):
    prompts = []
    worker = service(lambda ui: context(ui, [], lambda ui: ui.confirm('Waiting')))
    worker.prompt.connect(prompts.append)
    outcomes = collect(worker)
    request = worker.submit()
    qtbot.waitUntil(lambda: bool(prompts))
    if closing:
        worker.close()
        assert worker.wait(3000)
        with pytest.raises(RuntimeError):
            worker.submit()
    else:
        worker.cancel(request)
    qtbot.waitUntil(lambda: bool(outcomes))
    assert outcomes[0].status == 'cancelled'


def test_cancel_during_call_and_queued_job(service, qtbot):
    entered, release = Event(), Event()
    def hook(ui):
        entered.set()
        assert release.wait(3)
    worker = service(lambda ui: context(ui, [], hook))
    outcomes = collect(worker)
    first = worker.submit()
    second = worker.submit()
    qtbot.waitUntil(entered.is_set)
    worker.cancel(first)
    worker.cancel(second)
    release.set()
    qtbot.waitUntil(lambda: len(outcomes) == 2)
    assert [o.status for o in outcomes] == ['cancelled', 'cancelled']


def test_factory_exception_recovery(service, qtbot):
    attempts = []
    def factory(ui):
        attempts.append(1)
        if len(attempts) == 1:
            raise ValueError('fixture failure')
        return context(ui, [])
    worker = service(factory)
    outcomes = collect(worker)
    worker.submit()
    worker.submit()
    qtbot.waitUntil(lambda: len(outcomes) == 2)
    assert outcomes[0].status == 'error'
    assert outcomes[0].error == 'ValueError: fixture failure'
    assert outcomes[1].status == 'ok'


def test_scan_exception_and_notice_delivery(service, qtbot):
    calls = []
    notices = []
    def hook(ui):
        ui.log('literal <text>')
        ui.warn('fixture warning')
        ui.progress('scan', 1, 2)
        calls.append(1)
        if len(calls) == 1:
            raise OSError('scan failed')
    worker = service(lambda ui: context(ui, [], hook))
    worker.notice.connect(notices.append)
    outcomes = collect(worker)
    worker.submit()
    worker.submit('report')
    qtbot.waitUntil(lambda: len(outcomes) == 2)
    assert outcomes[0].status == 'error'
    assert outcomes[0].error == 'OSError: scan failed'
    assert outcomes[1].status == 'ok'
    assert [n.kind for n in notices] == ['log', 'warning', 'progress'] * 2
