"""Driver isolation and pull-only collection through hands.sh."""
import json
import os
from pathlib import Path
import time
import unittest

import harness

SB = None
AGY_DRIVER = dict.fromkeys(('ANTIGRAVITY_CSRF_TOKEN', 'ANTIGRAVITY_LS_ADDRESS',
                            'ANTIGRAVITY_CONVERSATION_ID', 'ANTIGRAVITY_ROOT_CONVERSATION_ID',
                            'ANTIGRAVITY_TRAJECTORY_ID', 'ANTIGRAVITY_PROJECT_ID',
                            'ANTIGRAVITY_SOURCE_METADATA', 'ANTIGRAVITY_LS_VERSION',
                            'ANTIGRAVITY_AGENT', 'ANTIGRAVITY_AGENTAPI_EXE',
                            'AGY_REQUIRE_AUTHENTICATED_UI_BOOTSTRAP'), 'test-parent')


def setUpModule():
    global SB
    SB = harness.SeatSandbox('pull')


def tearDownModule():
    SB.close()


class PullOnly(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.socket = harness.DriverSocket(SB.path('driver.sock'))

    @classmethod
    def tearDownClass(cls):
        cls.socket.close()

    def driver_env(self, **env):
        return dict(CLAUDE_CODE_MESSAGING_SOCKET=self.socket.path,
                    CLAUDE_CODE_MESSAGING_TOKEN='tok-stub', **env)

    def test_all_drivers_collect_new_and_resumed_turns_on_demand(self):
        hosts = {'claude': self.driver_env(), 'codex': {'CODEX_THREAD_ID': 'test-codex'},
                 'opencode': {'OPENCODE_SESSION_ID': 'test-opencode'}, 'agy': AGY_DRIVER}
        for host, env in hosts.items():
            with self.subTest(host=host):
                env = dict(AGY_DRIVER, **env)
                job, run = SB.start('pull-' + host, harness.SPECS[host], '--effort', 'low', **env)
                self.assertEqual(run.rc, 0, run.err)
                if host == 'opencode':
                    env['STUB_REPLAY'] = os.path.join(harness.FIXTURES,
                                                      'opencode-acp-resume-sample.jsonl')
                for turn in (1, 2):
                    if turn == 2:
                        self.assertEqual(SB.send(job, **env).rc, 0)
                    run = SB.wait(job, '--for', 'exit', '--status-only', '--timeout', '30', **env)
                    self.assertEqual(run.rc, 0, run.err)
                    status = json.loads(run.out)
                    report = Path(job, 'turn-%d' % turn, 'result.txt')
                    self.assertEqual((status['status'], status['turn'], status['result']),
                                     ('ok', turn, str(report)))
                    self.assertTrue(report.read_text().strip())
                    self.assertFalse(Path(job, 'driver').exists())
                    self.assertFalse(Path(job, 'pushes.jsonl').exists())
                self.assertEqual(SB.stub_log(job).events('push'), [])
                for launch in SB.stub_log(job).seats():
                    self.assertFalse(harness.DRIVER_NAMES.intersection(launch.env))
                    self.assertFalse(AGY_DRIVER.keys() & set(launch.env))
                self.assertEqual(self.socket.connections, [])

    def test_old_driver_and_pending_mail_stay_silent_on_ps_wait_and_resume(self):
        env = self.driver_env()
        job, run = SB.start('state/hands/legacy', harness.SPECS['claude'], **env)
        self.assertEqual(run.rc, 0)
        self.assertTrue(harness.gone(job))
        address = Path(job, 'driver')
        address.write_text(json.dumps({'host': 'claude', 'address': [self.socket.path, 'tok-stub']}))
        log = Path(job, 'pushes.jsonl')
        pending = '{"turn":1,"kind":"mail","what":"mail","text":"old mail","at":1}\n'
        log.write_text(pending)
        Path(job, 'outbox.jsonl').write_text('{"text":"old mail"}\n')
        self.assertEqual(SB.hands('ps', **env).rc, 0)
        self.assertEqual(SB.wait(job, **env).rc, 0)
        self.assertEqual(SB.send(job, **env).rc, 0)
        self.assertEqual(SB.wait(job, '--for', 'exit', '--timeout', '30', **env).rc, 0)
        self.assertEqual(harness.envelope(job)['turn'], 2)
        self.assertEqual(log.read_text(), pending)
        self.assertFalse(address.exists())
        self.assertEqual(self.socket.connections, [])

    def test_status_only_does_not_open_the_report(self):
        job, run = SB.one_shot('status-file', harness.SPECS['claude'])
        report = Path(job, 'turn-1/result.txt')
        self.assertIn(report.read_text().strip(), run.out)
        report.rename(report.with_suffix('.hidden'))
        for mode in ('turn', 'exit'):
            run = SB.wait(job, '--status-only', '--for', mode)
            self.assertEqual(run.rc, 0, run.err)
            self.assertEqual(json.loads(run.out)['result'], str(report))

    def test_running_mail_and_failed_status_exclude_seat_text(self):
        job, _ = SB.start('status-mail', harness.SPECS['claude'], STUB_MODE='park',
                          **self.driver_env())
        self.assertTrue(harness.wait_until(lambda: harness.agent(job).parked))
        run = SB.wait(job, '--status-only', '--timeout', '0')
        self.assertEqual((run.rc, json.loads(run.out)['status']), (1, 'running'))
        waiter = SB.popen('wait', job, '--status-only', '--for', 'mail', '--timeout', '10')
        for _ in range(40):
            if waiter.poll() is not None:
                break
            with open(os.path.join(job, 'outbox.jsonl'), 'a') as outbox:
                outbox.write('{"text":"mail for later"}\n')
            time.sleep(0.25)
        out, err = waiter.communicate(timeout=10)
        self.assertEqual(waiter.returncode, 0, err)
        self.assertEqual(json.loads(out), {'status': 'mail', 'dir': job})
        SB.stop(job)
        failed = SB.wait(job, '--status-only')
        status = json.loads(failed.out)
        self.assertEqual((failed.rc, status['status'], status['turn']), (1, 'incomplete', 1))
        self.assertNotIn('result', status)
        self.assertEqual(self.socket.connections, [])
        self.assertFalse(Path(job, 'pushes.jsonl').exists())

    def test_mail_files_ignore_symlinks(self):
        job, _ = SB.start('mail-links', harness.SPECS['claude'], STUB_MODE='park')
        self.assertTrue(harness.wait_until(lambda: harness.agent(job).parked))
        victim = Path(SB.write('mail-target', '{"text":"private"}\n'))
        for name in ('inbox.jsonl', 'outbox.jsonl'):
            mail = Path(job, name)
            mail.unlink()
            mail.symlink_to(victim)
        self.assertEqual(SB.hands('mail', job, 'overwrite').rc, 2)
        run = SB.wait(job, '--for', 'mail', '--timeout', '1')
        self.assertEqual((run.rc, run.json['status']), (1, 'running'))
        SB.stop(job)
        self.assertEqual(victim.read_text(), '{"text":"private"}\n')
        self.assertFalse(any(e.get('inbox') for e in harness.events(job)))

    def test_every_wire_takes_hands_idle_and_no_cli_sees_it(self):
        for cli, spec in harness.SPECS.items():
            job, _ = SB.start('idle-env-' + cli, spec, '--effort', 'low', '--cwd', SB.path('tmp'),
                              HANDS_IDLE='60')
            SB.wait(job, '--timeout', '30')
            time.sleep(1.5)
            up = bool(harness.wrapper_pids(job))   # the wrapper read it: it waits for a send
            SB.stop(job)
            self.assertTrue(up)
            for launch in SB.stub_log(job).launches():
                self.assertIn('PATH', launch.env)   # names are recorded: an absent one is absent
                self.assertNotIn('HANDS_IDLE', launch.env)

    def test_no_probe_cli_sees_the_driver(self):
        log = SB.path('probe-env.stub.jsonl')
        SB.hands('--probe', 'all', STUB_LOG=log,
                 **self.driver_env(CODEX_THREAD_ID='test-th', OPENCODE_SESSION_ID='test-ses',
                                   **AGY_DRIVER))
        launches = harness.StubLog(log).seats()
        self.assertEqual(sorted(launch.cli for launch in launches), sorted(harness.SPECS))
        for launch in launches:
            self.assertFalse(harness.DRIVER_NAMES & set(launch.env))
            self.assertFalse(AGY_DRIVER.keys() & set(launch.env))
        self.assertEqual(harness.StubLog(log).events('push'), [])


if __name__ == '__main__':
    harness.main('test_pull')
