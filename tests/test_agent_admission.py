import unittest
from unittest.mock import Mock, patch
from agent_loop import AgentLoop


class Admission(unittest.TestCase):
    def setUp(self):
        self.plan = Mock(return_value='{"finish":true}')
        self.loop = AgentLoop(None, self.plan)

    def request(self, key="request_test_001", goal="planner"):
        return self.loop.run("a", key, "查看今天待办", "inspect", "今天", goal)

    def assert_released(self):
        self.plan.assert_not_called()
        self.assertEqual(self.request()[1], 409)
        self.request("request_test_002")
        self.plan.assert_called_once()

    def test_timer_start_failure(self):
        with patch("agent_loop.threading.Timer.start", side_effect=RuntimeError):
            self.assertEqual(self.request()[1], 503)
        self.assert_released()

    def test_registry_failure(self):
        with patch.object(self.loop._tools, "catalog", side_effect=OSError):
            result, code = self.request()
        self.assertEqual((code, result["writes"]), (503, 0))
        self.assert_released()

    def test_missing_required_tool_fails_closed(self):
        with patch.object(self.loop._tools, "catalog", return_value={}):
            result, code = self.request(goal="agenda-read")
        self.assertEqual((code, result["reason"]), (422, "required_tool_unavailable"))
        self.assert_released()
