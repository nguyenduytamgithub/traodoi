"""Keep the release review gate strict about actual column-zero metadata."""
import unittest
import accept_review_exe


class ReviewAcceptanceMetadataTests(unittest.TestCase):
    def check_output(self, output):
        check = accept_review_exe.ReviewAcceptance()
        check.read = lambda project, agent: output
        check.assert_no_offer_or_debt('isolated-fixture')

    def test_guidance_and_quoted_yes_do_not_create_reply_debt(self):
        self.check_output(
            '  USER_REPLY_DUE=YES: always reply when due.\n'
            '| USER_REPLY_DUE=YES\n'
            '| DEBATE_REPLY_ALLOWED=YES\n'
            'USER_REPLY_DUE=NO\nDEBATE_REPLY_ALLOWED=NO\n')

    def test_actual_owner_or_peer_debt_still_fails_release_gate(self):
        for user, peer in (('YES', 'NO'), ('NO', 'YES')):
            with self.subTest(user=user, peer=peer), self.assertRaises(AssertionError):
                self.check_output(f'USER_REPLY_DUE={user}\nDEBATE_REPLY_ALLOWED={peer}\n')

    def test_empty_read_has_no_offer_or_debt(self):
        self.check_output('')


if __name__ == '__main__':
    unittest.main()
