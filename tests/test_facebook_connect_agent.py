"""Safety and behavior tests for the isolated Facebook Connect dry-run agent."""

import unittest

from facebook_connect.agent import (
    FacebookConnectAgent,
    FacebookConnectConfig,
    FacebookPublishBlocked,
)


class TestFacebookConnectAgent(unittest.TestCase):
    def setUp(self):
        self.agent = FacebookConnectAgent()

    def test_default_configuration_is_dry_run_and_disabled(self):
        self.assertTrue(self.agent.config.dry_run)
        self.assertFalse(self.agent.config.publishing_enabled)

    def test_live_mode_cannot_be_enabled(self):
        with self.assertRaises(ValueError):
            FacebookConnectConfig(dry_run=False)
        with self.assertRaises(ValueError):
            FacebookConnectConfig(publishing_enabled=True)

    def test_approval_and_page_admin_confirmation_cannot_be_disabled(self):
        with self.assertRaises(ValueError):
            FacebookConnectConfig(require_owner_approval=False)
        with self.assertRaises(ValueError):
            FacebookConnectConfig(require_page_admin_confirmation=False)

    def test_create_draft_has_no_external_side_effects(self):
        draft = self.agent.create_draft("A new product update", campaign="launch")
        self.assertEqual(draft["status"], "draft")
        self.assertTrue(draft["dry_run"])
        self.assertFalse(draft["published"])
        self.assertFalse(draft["external_request_made"])
        self.assertTrue(draft["requires_owner_approval"])
        self.assertTrue(draft["requires_page_admin_confirmation"])

    def test_run_returns_only_drafts(self):
        result = self.agent.run([
            {"message": "Post one", "campaign": "campaign-a"},
            {"message": "Post two", "campaign": "campaign-b"},
        ])
        self.assertEqual(result["mode"], "DRY_RUN")
        self.assertEqual(result["draft_count"], 2)
        self.assertEqual(result["published_count"], 0)
        self.assertEqual(result["external_requests"], 0)

    def test_empty_post_is_rejected(self):
        with self.assertRaises(ValueError):
            self.agent.create_draft("   ")

    def test_publish_always_fails_closed(self):
        with self.assertRaises(FacebookPublishBlocked):
            self.agent.publish("anything")


if __name__ == "__main__":
    unittest.main()
