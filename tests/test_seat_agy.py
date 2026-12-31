"""Google Antigravity stream-json seats."""
import json
from unittest.mock import Mock

import harness
import wires
from harness import agent, envelope, events, result

AGY = harness.SPECS['agy']


class AgySeats(harness.SeatChecks):
    def setUp(self):
        self.sb = harness.Sandbox('agy')
        self.addCleanup(self.sb.close)

    def test_helium_reads_a_file_and_resumes(self):
        job, run = self.sb.one_shot('read', AGY, '--effort', 'low')
        self.assertEqual(run.rc, 0, run.err)
        self.assertEqual(result(job), 'violet\n')
        self.assertEqual(envelope(job)['session'], 'agy-session')
        self.assertEqual(envelope(job)['delivery'], 'queue')
        cli = agent(job)
        for flag, value in [('--model', 'gemini-helium-low'), ('--effort', 'low'),
                            ('--input-format', 'stream-json'), ('--output-format', 'stream-json')]:
            self.assertEqual(cli.argv[cli.argv.index(flag) + 1], value)
        self.assertIn('--dangerously-skip-permissions', cli.argv)
        self.assertIn('--disable-slash-commands', cli.argv)
        self.assertIn('--no-server', cli.argv)
        self.assertVocabulary(events(job), ['text', 'tool_call', 'tool_result', 'usage'],
                              ['ok'], 'violet', result(job))
        self.assertIn('task', json.loads(cli.lines[0])['message']['content'])
        tools = [e for e in events(job) if e['kind'].startswith('tool')]
        self.assertEqual([e['kind'] for e in tools], ['tool_call', 'tool_result'])
        self.assertEqual(tools[0]['tool'], 'read_file')
        self.assertEqual(tools[0]['call'], tools[1]['call'])

        self.assertEqual(self.sb.send(job, HANDS_IDLE='15').rc, 0)
        self.sb.wait(job, '--timeout', '10')
        argv = agent(job, 1).argv
        self.assertEqual(argv[argv.index('--conversation') + 1], 'agy-session')
        self.assertEqual(result(job, 2), 'one\n')
        self.assertEqual(self.sb.send(job).rc, 0)
        self.sb.wait(job, '--timeout', '10')
        self.assertEqual(result(job, 3), 'two\n')
        self.assertEqual(envelope(job, 3)['usage'],
                         {'in': 2139, 'out': 21, 'reasoning': 19, 'cache_read': 10349})

    def test_file_written_once_and_followup_uses_same_process(self):
        job, run = self.sb.start('write', AGY, STUB_MODE='write', HANDS_IDLE='15')
        self.assertEqual(run.rc, 0, run.err)
        sent = self.sb.send(job)
        self.assertEqual(sent.json['expect'], 2)
        self.sb.wait(job, '--timeout', '10')
        self.assertEqual(result(job, 1), 'DONE\n')
        self.assertEqual(result(job, 2), 'hello.txt\n')
        self.assertEqual(len(self.sb.stub_log(job).seats()), 1)
        self.assertEqual([e['path'] for e in events(job) if e['kind'] == 'file'],
                         ['/work/hello.txt'])

    def test_quota_failure_discards_partial_response(self):
        job, run = self.sb.one_shot('quota', AGY, STUB_MODE='quota')
        self.assertEqual(run.rc, 1)
        self.assertEqual(envelope(job)['status'], 'provider-quota-dead')
        self.assertEqual(envelope(job)['reset'], 'resets at 4pm')
        self.assertEqual(result(job, 1), '')

    def test_login_failure_before_init(self):
        job, _ = self.sb.one_shot('auth', AGY, STUB_MODE='auth')
        self.assertEqual(envelope(job)['status'], 'auth-expired')
        self.assertFalse(envelope(job).get('session'))

    def test_partial_model_text_cannot_classify_a_failure(self):
        for name, text in [('quota', 'Quota exceeded'), ('auth', 'Not logged in')]:
            with self.subTest(name=name):
                job, _ = self.sb.one_shot(name, AGY, STUB_MODE='failure',
                                          STUB_STATUS='ERROR', STUB_PARTIAL=text)
                self.assertEqual(envelope(job)['status'], 'error')
                self.assertEqual(result(job, 1), '')
                self.assertFalse(any(text in str(e) for e in events(job)))

    def test_provider_cancellation_discards_partial_text(self):
        for status in ('CANCELED', 'INTERRUPTED', 'CANCELLED'):
            with self.subTest(status=status):
                job, _ = self.sb.one_shot(status, AGY, STUB_MODE='failure',
                                          STUB_STATUS=status, STUB_PARTIAL='partial')
                self.assertEqual(envelope(job)['status'], 'cancelled')
                self.assertEqual(result(job, 1), '')

    def test_terminal_steps_close_once_and_keep_the_tool_name(self):
        for state, expected in [('CANCELED', 'cancelled'), ('CANCELLED', 'cancelled'),
                                ('DONE', 'ok'), ('FAILED', 'error')]:
            with self.subTest(state=state):
                found = []
                owner = Mock()
                owner.record_event = found.append
                wire = wires.AgyTranslator(0, None, owner)
                step = {'step_type': 'tool', 'step_index': 2, 'state': 'ACTIVE',
                        'tool_name': 'write_file', 'tool_info': {'parameters': {'Path': '/file'}}}
                wire.feed({'event': 'step_update', 'step_update': step})
                del step['tool_name']
                step['state'] = state
                for _ in range(2):
                    wire.feed({'event': 'step_update', 'step_update': step})
                self.assertFalse(wire.current.open_calls)
                self.assertEqual([e['kind'] for e in found],
                                 ['turn_start', 'tool_call', 'file', 'tool_result'])
                self.assertEqual(found[-1]['tool'], 'write_file')
                self.assertEqual(found[-1]['status'], expected)

    def test_changed_session_on_resume_is_refused(self):
        job, _ = self.sb.one_shot('resume', AGY)
        self.sb.send(job, STUB_MODE='changed')
        self.sb.wait(job, '--timeout', '10')
        self.assertEqual(envelope(job, 2)['reason'], 'session-changed')
        self.assertEqual(result(job, 2), '')

    def test_driver_mail_queues_another_turn(self):
        job, _ = self.sb.start('mail', AGY, STUB_MODE='write', HANDS_IDLE='15')
        self.sb.wait(job, '--timeout', '10')
        self.assertEqual(self.sb.hands('mail', job, 'note').rc, 0)
        self.assertTrue(harness.file_exists(job, 'turn-2', 'envelope.json'))
        message = json.loads(agent(job).lines[1])['message']['content']
        self.assertEqual(message, 'MAIL from driver:\nnote')

    def test_stop_and_timeout_keep_the_session(self):
        job, _ = self.sb.start('stop', AGY, STUB_MODE='park')
        self.assertTrue(harness.wait_until(lambda: harness.turn_started(job)))
        self.sb.stop(job)
        self.assertEqual(envelope(job)['status'], 'incomplete')
        self.assertEqual(envelope(job)['session'], 'agy-session')
        job, _ = self.sb.one_shot('deadline', AGY, '--timeout', '2', STUB_MODE='park')
        self.assertEqual(envelope(job)['status'], 'timeout')
        self.assertEqual(envelope(job)['session'], 'agy-session')
