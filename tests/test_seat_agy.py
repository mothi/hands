"""Google Antigravity stream-json seats."""
import json
import unittest

import harness
from harness import agent, envelope, events, result

AGY = harness.SPECS['agy']


class AgySeats(unittest.TestCase):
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
