"""Persistent activation decisions, including interruption and same-release config updates."""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('gateway_activation_journal', ROOT / 'roles/orchestrator_gateway/files/gateway-activation.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class Fixture:
    def __init__(self, root):
        self.paths = [root / 'gateway.service', root / 'gateway.env', root / 'readiness.py']
        self.original = [b'[Service]\nExecStart=/old\n', b'ORCHESTRATOR_RELEASE_ID=old\n', b'# previous readiness\n']
        for p, data, mode in zip(self.paths, self.original, [0o644, 0o640, 0o755]):
            p.write_bytes(data)
            p.chmod(mode)
        self.now = 100
        self.invocation = 'first'
        self.release = 'old'
        self.state = 'active'
        self.calls = []
        self.delay_restart = False
        self.fail_restart = False
        self.journal = module.Activation(root / 'journal', check_health=self.health, control=self.control, clock=lambda: self.now)

    def health(self, _):
        return {'ready': True, 'release_id': self.release} if self.state == 'active' else {}

    def control(self, *args):
        self.calls.append(args)
        if args[0] == 'show':
            return self.invocation if 'InvocationID' in args else self.state if 'ActiveState' in args else 'loaded'
        if args[0] == 'restart':
            self.invocation += '-restarted'
            self.release = self.paths[1].read_text().split('=', 1)[1].strip()
            self.state = 'failed' if self.fail_restart else 'activating' if self.delay_restart else 'active'
        return ''

    def assert_recovery_replay(self, expected='idle'):
        root = self.journal.root
        receipt = root / 'last.json'
        before = receipt.read_bytes() if receipt.exists() else None
        offset = len(self.calls)
        fresh = module.Activation(root, check_health=self.health, control=self.control, clock=lambda: self.now)
        assert fresh.recover()['status'] == expected
        assert all(call[0] == 'show' for call in self.calls[offset:])
        assert (receipt.read_bytes() if receipt.exists() else None) == before
        assert fresh.pending.exists() == (expected == 'manual_attention')

    def begin(self, target='new'):
        return self.journal.begin('gateway.service', self.paths, target, 'http://127.0.0.1:8010/health?strict=true', 5, 30)

    def write_target(self, release='new'):
        self.paths[0].write_text('[Service]\nExecStart=/new\n')
        self.paths[1].write_text('ORCHESTRATOR_RELEASE_ID=' + release + '\n')
        self.paths[2].write_text('# new readiness\n')

    def assert_restored(self):
        assert [p.read_bytes() for p in self.paths] == self.original
        assert [p.stat().st_mode & 0o777 for p in self.paths] == [0o644, 0o640, 0o755]


def test_prepared_controller_loss_restores_files_without_restarting_old_process(tmp_path):
    f = Fixture(tmp_path)
    f.begin(); f.write_target()
    assert f.journal.recover()['status'] == 'waiting'
    f.now += 6
    assert f.journal.recover()['status'] == 'waiting'
    f.now += 54
    assert f.journal.recover()['status'] == 'restored'
    f.assert_restored()
    assert sum(c[0] == 'daemon-reload' for c in f.calls) == 1
    assert not any(c[0] == 'restart' for c in f.calls)
    assert f.journal.recover()['status'] == 'idle'


def test_failed_new_start_recovers_previous_identity(tmp_path):
    f = Fixture(tmp_path)
    f.begin(); f.write_target(); f.journal.arm()
    f.invocation = 'failed-new'; f.state = 'failed'
    assert f.journal.recover()['status'] == 'waiting'
    f.now += 60
    assert f.journal.recover()['status'] == 'restored'
    f.assert_restored()
    assert f.release == 'old'
    assert sum(c[0] == 'restart' for c in f.calls) == 1


def test_recovery_wait_does_not_repeat_reload_or_restart(tmp_path):
    f = Fixture(tmp_path)
    f.begin(); f.write_target(); f.journal.arm()
    f.invocation = 'new'; f.release = 'new'
    f.delay_restart = True
    assert f.journal.recover(force=True)['status'] == 'recovering'
    for _ in range(4):
        assert f.journal.recover()['status'] == 'recovering'
    assert sum(c[0] == 'daemon-reload' for c in f.calls) == 1
    assert sum(c[0] == 'restart' for c in f.calls) == 1
    f.state = 'active'
    assert f.journal.recover()['status'] == 'restored'


def test_healthy_target_after_controller_loss_is_adopted_and_commit_is_idempotent(tmp_path):
    f = Fixture(tmp_path)
    tx = f.begin(); f.write_target(); f.journal.arm()
    f.invocation = 'new'; f.release = 'new'
    assert f.journal.recover()['status'] == 'waiting'
    f.now += 60
    assert f.journal.recover()['status'] == 'accepted'
    assert f.journal.commit(tx['id'])['status'] == 'accepted'
    assert not any(c[0] in ('daemon-reload', 'restart') for c in f.calls)


def test_same_release_config_change_requires_a_new_invocation_after_arm(tmp_path):
    f = Fixture(tmp_path)
    f.begin(target='old'); f.write_target(release='old'); f.journal.arm()
    with pytest.raises(ValueError, match='not strictly ready'):
        f.journal.commit()
    f.invocation = 'new-config'
    assert f.journal.commit()['status'] == 'accepted'


def test_unlaunched_armed_deployment_rolls_back_after_short_launch_timeout(tmp_path):
    f = Fixture(tmp_path)
    f.begin(); f.write_target(); f.journal.arm()
    f.now += 6
    assert f.journal.recover()['status'] == 'waiting'
    f.now += 54
    assert f.journal.recover()['status'] == 'restored'
    f.assert_restored()


def test_changed_target_files_cannot_be_adopted(tmp_path):
    f = Fixture(tmp_path)
    f.begin(); f.write_target(); f.journal.arm()
    f.invocation = 'new'; f.release = 'new'
    f.paths[0].write_text('unexpected drift')
    assert f.journal.recover()['status'] == 'waiting'
    f.now += 60
    assert f.journal.recover()['status'] == 'restored'
    f.assert_restored()


def test_corrupt_baseline_is_latched_before_any_activation_file_is_restored(tmp_path):
    f = Fixture(tmp_path)
    f.begin(); f.write_target(); f.journal.arm()
    (f.journal.pending / 'previous-1').write_text('corrupt')
    before = [p.read_bytes() for p in f.paths]
    assert f.journal.recover(force=True)['status'] == 'manual_attention'
    assert [p.read_bytes() for p in f.paths] == before
    assert not (f.journal.pending / 'armed').exists()
    count = len(f.calls)
    assert f.journal.recover()['status'] == 'manual_attention'
    assert len(f.calls) == count


def test_failed_recovery_is_latched_and_does_not_restart_forever(tmp_path):
    f = Fixture(tmp_path)
    f.begin(); f.write_target(); f.journal.arm()
    f.invocation = 'new'; f.release = 'new'; f.fail_restart = True
    assert f.journal.recover(force=True)['status'] == 'manual_attention'
    assert not (f.journal.pending / 'armed').exists()
    before_restarts = sum(c[0] == 'restart' for c in f.calls)
    f.journal.recover()
    assert sum(c[0] == 'restart' for c in f.calls) == before_restarts


def test_failed_recovery_closes_as_restored_when_exact_baseline_is_live_and_ready(tmp_path):
    f = Fixture(tmp_path)
    f.begin(); f.write_target(); f.journal.arm()
    f.invocation = 'new'; f.release = 'new'; f.fail_restart = True
    assert f.journal.recover(force=True)['status'] == 'manual_attention'
    f.assert_restored()

    # The failed start has since recovered without changing the journalled baseline.
    f.fail_restart = False; f.state = 'active'; f.release = 'old'
    before_restarts = sum(c[0] == 'restart' for c in f.calls)
    assert f.journal.recover()['status'] == 'restored'
    f.assert_restored()
    assert not f.journal.pending.exists()
    assert json.loads((f.journal.root / 'last.json').read_text())['status'] == 'restored'
    assert sum(c[0] == 'restart' for c in f.calls) == before_restarts


def test_failed_recovery_does_not_close_when_live_files_differ_from_baseline(tmp_path):
    f = Fixture(tmp_path)
    f.begin(); f.write_target(); f.journal.arm()
    f.invocation = 'new'; f.release = 'new'; f.fail_restart = True
    assert f.journal.recover(force=True)['status'] == 'manual_attention'
    f.state = 'active'; f.release = 'old'
    f.paths[1].write_text('ORCHESTRATOR_RELEASE_ID=unexpected\n')
    before = [p.read_bytes() for p in f.paths]
    assert f.journal.recover()['status'] == 'manual_attention'
    assert [p.read_bytes() for p in f.paths] == before
    assert f.journal.pending.exists()


def test_unreadable_journal_is_latched_without_writing_activation_files(tmp_path):
    f = Fixture(tmp_path)
    f.begin()
    (f.journal.pending / 'metadata.json').write_text('incomplete JSON')
    assert f.journal.recover()['status'] == 'manual_attention'
    assert not (f.journal.pending / 'armed').exists()
    f.assert_restored()


def test_committed_receipt_survives_interrupted_pending_cleanup(tmp_path, monkeypatch):
    f = Fixture(tmp_path)
    tx = f.begin(); f.write_target(); f.journal.arm()
    f.release = 'new'; f.invocation = 'new'
    original = module.shutil.rmtree
    monkeypatch.setattr(module.shutil, 'rmtree', lambda _: (_ for _ in ()).throw(OSError('interrupted cleanup')))
    with pytest.raises(OSError):
        f.journal.commit()
    monkeypatch.setattr(module.shutil, 'rmtree', original)
    assert f.journal.recover()['status'] == 'accepted'
    assert not f.journal.pending.exists()
    assert json.loads((f.journal.root / 'last.json').read_text())['id'] == tx['id']


def test_role_journals_before_mutation_arms_before_start_and_commits_after_health():
    import yaml
    tasks = yaml.safe_load((ROOT / 'roles/orchestrator_gateway/tasks/main.yml').read_text())
    names = [t['name'] for t in tasks]
    assert names.index('Recover any earlier interrupted gateway activation before deploying') < names.index('Read prior gateway activation files for rollback')
    assert names.index('Install durable gateway activation recovery') < names.index('Resolve a failed activation only after verified restoration') < names.index('Install activation recovery units')
    assert names.index('Stop deployment when failed activation recovery remains unverified') < names.index('Activate and verify the staged gateway with rollback')
    assert 'failed_when' in next(t for t in tasks if t['name'] == 'Recover any earlier interrupted gateway activation before deploying')
    block = next(t['block'] for t in tasks if t['name'] == 'Activate and verify the staged gateway with rollback')
    names = [t['name'] for t in block]
    assert names.index('Journal the previous gateway before changing activation files') < names.index('Render gateway non-secret environment')
    assert names.index('Arm recovery before requesting gateway activation') < names.index('Establish persistent gateway state')
    assert names.index('Verify the activated gateway identity and readiness') < names.index('Commit the strictly verified activation journal')


def test_prepared_environment_only_loss_needs_no_daemon_reload(tmp_path):
    f = Fixture(tmp_path)
    f.begin(); f.paths[1].write_text('ORCHESTRATOR_RELEASE_ID=new\n')
    f.now += 6
    assert f.journal.recover()['status'] == 'waiting'
    f.now += 54
    assert f.journal.recover()['status'] == 'restored'
    f.assert_restored()
    assert not any(c[0] in ('daemon-reload', 'restart') for c in f.calls)


def test_real_ansible_template_comparison_recognizes_an_unchanged_activation(tmp_path):
    import base64
    import shutil
    import subprocess
    import sys
    import yaml
    source_role = ROOT / 'roles/orchestrator_gateway'
    role = tmp_path / 'roles/render_gateway'
    for name in ['tasks', 'defaults', 'files', 'templates']:(role / name).mkdir(parents=True, exist_ok=True)
    shutil.copytree(source_role / 'templates', role / 'templates', dirs_exist_ok=True)
    shutil.copyfile(source_role / 'defaults/main.yml', role / 'defaults/main.yml')
    shutil.copyfile(source_role / 'files/gateway-readiness.py', role / 'files/gateway-readiness.py')
    all_tasks = yaml.safe_load((source_role / 'tasks/main.yml').read_text())

    def walk(items):
        for item in items:
            yield item
            yield from walk(item.get('block', []))
            yield from walk(item.get('rescue', []))

    names = [t['name'] for t in all_tasks]
    compare = names.index('Determine whether activation files need to change')
    prepare = names.index('Decide whether an existing gateway needs a pre-journal drain')
    assert compare < prepare < names.index('Protect pre-journal R5 drain with owned-drain rollback')
    assert names.index('Protect pre-journal R5 drain with owned-drain rollback') < names.index(
        'Activate and verify the staged gateway with rollback')
    drain = next(t for t in walk(all_tasks)
                 if t['name'] == 'Drain before the activation journal launch deadline begins')
    assert drain['ansible.builtin.include_tasks']['file'] == '../../../tasks/r5_drain.yml'
    assert drain['when'] == 'orchestrator_gateway_r5_prepared | bool'
    assert drain['vars']['r5_gateway'] is True
    decisions = [all_tasks[compare], all_tasks[prepare]]
    expected = {'results': [
        {'content': "{{ lookup('ansible.builtin.template', 'orchestrator-gateway.service.j2') | b64encode }}"},
        {'content': "{{ lookup('ansible.builtin.template', 'gateway.env.j2') | b64encode }}"},
        {'content': "{{ lookup('ansible.builtin.file', role_path ~ '/files/gateway-readiness.py') | b64encode }}"},
    ]}
    tasks = [
        *decisions,
        {'ansible.builtin.assert': {'that': [
            'orchestrator_gateway_activation_required | bool',
            'orchestrator_gateway_r5_prepared | bool',
        ]}},
        {'ansible.builtin.set_fact': {'orchestrator_gateway_previous_activation': expected}},
        *decisions,
        {'ansible.builtin.assert': {'that': [
            'not (orchestrator_gateway_activation_required | bool)',
            'not (orchestrator_gateway_r5_prepared | bool)',
        ]}},
    ]
    (role / 'tasks/main.yml').write_text(yaml.safe_dump(tasks))
    variables = yaml.safe_load((ROOT / 'inventory/production/host_vars/ai-5820-01.yml').read_text())
    variables['orchestrator_gateway_previous_activation'] = {'results': [{'content': base64.b64encode(b'old').decode()} for _ in range(3)]}
    play = tmp_path / 'render.yml'
    play.write_text(yaml.safe_dump([{'hosts': 'localhost', 'gather_facts': False, 'become': False,
        'vars': variables, 'roles': ['render_gateway']}]))
    result = subprocess.run([str(Path(sys.executable).parent / 'ansible-playbook'), '-i', 'localhost,', '-c', 'local', str(play)],
                            cwd=ROOT, text=True, capture_output=True, timeout=45)
    assert result.returncode == 0, result.stdout + result.stderr


def test_first_install_waits_for_observed_stop(tmp_path):
    f = Fixture(tmp_path)
    for path in f.paths:
        path.unlink()
    f.begin()
    f.write_target()
    f.journal.arm()
    assert f.journal.recover(force=True)['status'] == 'recovering'
    assert all(path.exists() for path in f.paths)
    f.state = 'deactivating'
    assert f.journal.recover()['status'] == 'recovering'
    assert sum(call[0] == 'stop' for call in f.calls) == 1
    f.state = 'inactive'
    assert f.journal.recover()['status'] == 'stopped_first_install'
    assert not f.journal.pending.exists()
    assert not any(path.exists() for path in f.paths)
    f.assert_recovery_replay()


def test_first_install_stop_timeout_retains_journal(tmp_path):
    f = Fixture(tmp_path)
    for path in f.paths:
        path.unlink()
    f.begin()
    f.write_target()
    f.journal.recover(force=True)
    f.now += 31
    assert f.journal.recover()['status'] == 'manual_attention'
    assert f.journal.pending.exists()


def test_async_same_release_restart_requires_replacement_even_after_timeout(tmp_path):
    f = Fixture(tmp_path)
    f.begin('old')
    f.write_target('old')
    f.journal.arm()
    f.invocation = 'bad-config'

    def queued(*args):
        if args[0] == 'restart':
            f.calls.append(args)
            return ''
        return f.control(*args)

    f.journal.control = queued
    assert f.journal.recover(force=True)['status'] == 'recovering'
    f.now += 31
    assert f.journal.recover()['status'] == 'manual_attention'
    assert f.journal.recover()['status'] == 'manual_attention'
    f.invocation = 'restored-config'
    assert f.journal.recover()['status'] == 'restored'
    assert sum(call[0] == 'restart' for call in f.calls) == 1
    f.assert_recovery_replay()


@pytest.mark.parametrize('drift', ['content', 'mode'])
def test_delayed_restore_rechecks_baseline(tmp_path, drift):
    f = Fixture(tmp_path)
    f.begin()
    f.write_target()
    f.journal.arm()
    f.invocation = 'bad'
    f.delay_restart = True
    assert f.journal.recover(force=True)['status'] == 'recovering'
    if drift == 'content':
        f.write_target()
    else:
        f.paths[1].chmod(0o666)
    f.state = 'active'
    assert f.journal.recover()['status'] == 'manual_attention'
    assert f.journal.pending.exists()
    f.assert_recovery_replay('manual_attention')
    for path, data, mode in zip(f.paths, f.original, [0o644, 0o640, 0o755]):
        path.write_bytes(data)
        path.chmod(mode)
    assert f.journal.recover()['status'] == 'restored'
    f.assert_restored()
    f.assert_recovery_replay()


@pytest.mark.parametrize('receipt', ['{', 'null', '[]', pytest.param('[' * 20000, id='nested')])
def test_malformed_history_does_not_block_valid_pending_recovery(tmp_path, receipt):
    f = Fixture(tmp_path)
    tx = f.begin()
    f.write_target()
    (f.journal.root / 'last.json').write_text(receipt)
    assert f.journal.recover(force=True)['status'] == 'restored'
    f.assert_restored()
    assert json.loads((f.journal.root / 'last.json').read_text())['id'] == tx['id']
    f.assert_recovery_replay()


def test_partial_receipt_cannot_discard_matching_pending_activation(tmp_path):
    f = Fixture(tmp_path)
    tx = f.begin()
    f.write_target()
    (f.journal.root / 'last.json').write_text(json.dumps({'id': tx['id'], 'status': 'accepted'}))
    assert f.journal.recover(force=True)['status'] == 'restored'
    f.assert_restored()


def test_nonfinite_receipt_cannot_discard_pending_activation(tmp_path):
    f = Fixture(tmp_path)
    f.begin()
    f.write_target()
    receipt = dict(f.journal.read(), status='accepted', finished_at=float('nan'))
    (f.journal.root / 'last.json').write_text(json.dumps(receipt))
    assert f.journal.recover(force=True)['status'] == 'restored'
    f.assert_restored()


@pytest.mark.parametrize("armed,status", [
    (False, "accepted"), (False, "restored"), (False, "stopped_first_install"),
    (True, "restored"), (True, "stopped_first_install"),
])
def test_impossible_receipt_cannot_discard_pending_baseline(tmp_path, armed, status):
    f = Fixture(tmp_path)
    f.begin()
    f.write_target()
    if armed:
        f.journal.arm()
    pending = f.journal.read()
    receipt = {key: pending[key] for key in ("id", "previous_release", "target_release")}
    receipt.update(status=status, finished_at=f.now)
    (f.journal.root / "last.json").write_text(json.dumps(receipt))
    assert f.journal.recover(force=True)["status"] == "restored"
    f.assert_restored()
    assert f.journal.recover()["status"] == "idle"


def test_restored_receipt_survives_interrupted_cleanup(tmp_path, monkeypatch):
    f = Fixture(tmp_path)
    f.begin()
    f.write_target()
    with monkeypatch.context() as patch:
        patch.setattr(module.shutil, "rmtree", lambda _: (_ for _ in ()).throw(SystemExit()))
        with pytest.raises(SystemExit):
            f.journal.recover(force=True)
    f.assert_restored()
    f.calls.clear()
    assert f.journal.recover()["status"] == "restored"
    assert not f.calls
    assert not f.journal.pending.exists()


@pytest.mark.parametrize('drift', ['invocation', 'state', 'content', 'partial'])
def test_target_rechecks_after_health(tmp_path, drift):
    f = Fixture(tmp_path)
    tx = f.begin()
    f.write_target()
    f.journal.arm()
    f.invocation = f.release = 'new'
    armed = f.journal.read()
    if drift == 'partial':
        f.journal.write(dict(armed, target_files=dict(list(armed['target_files'].items())[:1])))

    def race(url):
        response = f.health(url)
        if drift == 'invocation':
            f.invocation = 'replacement'
        elif drift == 'state':
            f.state = 'deactivating'
        elif drift == 'content':
            f.paths[1].write_text('changed')
        return response

    f.journal.check_health = race
    with pytest.raises(ValueError, match='not strictly ready'):
        f.journal.commit(tx['id'])
    assert f.journal.pending.exists() and not (f.journal.root / 'last.json').exists()
    f.journal.check_health = f.health
    f.state = 'active'
    f.write_target()
    if drift == 'partial':
        f.journal.write(armed)
    assert f.journal.commit(tx['id'])['status'] == 'accepted'
    assert f.journal.commit(tx['id'])['status'] == 'accepted'


def test_restore_rechecks_after_health(tmp_path):
    f = Fixture(tmp_path)
    f.begin()
    f.write_target()
    f.journal.arm()
    f.invocation = 'bad'
    f.delay_restart = True
    assert f.journal.recover(force=True)['status'] == 'recovering'

    def race(url):
        response = f.health(url)
        f.state = 'deactivating'
        return response

    f.state = 'active'
    f.journal.check_health = race
    assert f.journal.recover()['status'] == 'recovering'
    assert f.journal.pending.exists() and not (f.journal.root / 'last.json').exists()
    f.state = 'active'
    f.journal.check_health = f.health
    assert f.journal.recover()['status'] == 'restored'
    assert f.journal.recover()['status'] == 'idle'
    assert sum(call[0] == 'restart' for call in f.calls) == 1


@pytest.mark.parametrize('change', [
    {'target_release': ' '}, {'previous_release': False}, {'finished_at': True},
    {'finished_at': float('inf')}, {'finished_at': -1}, {}, None,
])
def test_commit_replay_requires_complete_receipt(tmp_path, change):
    f = Fixture(tmp_path)
    path = f.journal.root / 'last.json'
    path.parent.mkdir(exist_ok=True)
    receipt = dict(id='tx', status='accepted', previous_release=None, target_release='new', finished_at=100)
    path.write_text(json.dumps(receipt))
    assert f.journal.commit('tx') == receipt
    if change is None:
        del receipt['previous_release']
    elif change:
        receipt.update(change)
    else:
        receipt = dict(id='tx', status='accepted')
    path.write_text(json.dumps(receipt))
    with pytest.raises(ValueError):
        f.journal.commit('tx')
    assert path.read_text() == json.dumps(receipt)


@pytest.mark.parametrize('pending', [False, True])
def test_duplicate_receipt_status(tmp_path, pending):
    f = Fixture(tmp_path)
    tx = f.begin()
    f.write_target()
    f.journal.arm()
    receipt = dict(id=tx['id'], status='accepted', previous_release='old', target_release='new', finished_at=100)
    path = f.journal.root / 'last.json'
    if not pending:
        f.invocation = f.release = 'new'
        f.journal.commit(tx['id'])
    path.write_text('{"status":"manual_attention",' + json.dumps(receipt)[1:])
    if pending:
        assert f.journal.recover(force=True)['status'] == 'restored'
        f.assert_restored()
    else:
        with pytest.raises(ValueError):
            f.journal.commit(tx['id'])


@pytest.mark.parametrize("status", ["accepted", "restored"])
@pytest.mark.parametrize("error", [SystemExit, OSError])
def test_partial_terminal_cleanup_preserves_receipt(tmp_path, monkeypatch, status, error):
    f = Fixture(tmp_path)
    f.begin()
    f.write_target()
    if status == "accepted":
        f.journal.arm()
        f.release = "new"
        f.invocation = "new"

    def interrupt(directory):
        (directory / "metadata.json").unlink()
        raise error("partial cleanup")

    with monkeypatch.context() as patch:
        patch.setattr(module.shutil, "rmtree", interrupt)
        with pytest.raises(error):
            if status == "accepted":
                f.journal.commit()
            else:
                f.journal.recover(force=True)
    receipt = f.journal.root / "last.json"
    before = receipt.read_bytes()
    f.calls.clear()
    fresh = module.Activation(f.journal.root, check_health=f.health, control=f.control)
    assert fresh.recover()["status"] == status
    assert receipt.read_bytes() == before
    assert not any(p.is_dir() for p in fresh.root.iterdir())
    assert fresh.recover()["status"] == "idle"
    assert not f.calls
