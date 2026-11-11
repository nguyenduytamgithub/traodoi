"""Both product grants reach the Mac adapter; UI effects stay in an isolated boundary."""
import unittest
from pathlib import Path
from test_autostart import AutoStartTests, Runner
from traodoi_autostart import AutoStart
from traodoi_bridge import write_mapping_atomic


class MacAuditStartTests(unittest.TestCase):
    setUp_base = AutoStartTests.setUp_base
    events = AutoStartTests.events
    begin_round = AutoStartTests.begin_round
    parent_call = AutoStartTests.parent_call
    record = AutoStartTests.record
    grant = AutoStartTests.grant
    step = AutoStartTests.step

    def setUp(self):
        AutoStartTests.setUp(self)
        self.data = Path(self.temp.name)/'mac-data'
        write_mapping_atomic(self.data/'account/org/local_parent.json',dict(
            cliSessionId='primary-claude',title='Audit parent',isArchived=False,
            sessionId='local_11111111-2222-3333-4444-555555555555',
            cwd=str(self.project),originCwd=str(self.project),worktreePath=None))

    def auto(self, runner, idle=600.0):
        return AutoStart(self.dispatch,runner=runner,idle=lambda:idle,claude_home=self.home,
            data_root=self.data,platform='darwin')

    test_one_start = AutoStartTests.test_current_grant_presses_the_unique_card_exactly_once
    test_no_grant = AutoStartTests.test_never_presses_without_a_current_grant
    test_busy = AutoStartTests.test_busy_locked_or_unknown_idle_presses_nothing

    def test_exact_native_parent_is_passed_to_adapter(self):
        runner = Runner()
        self.assertEqual('invoked',self.step(runner))
        self.assertEqual('local_11111111-2222-3333-4444-555555555555',runner.calls[0]['parent_local_id'])
        self.assertTrue(runner.calls[0]['card_title'].startswith('TraoDoi rà độc lập · '))
