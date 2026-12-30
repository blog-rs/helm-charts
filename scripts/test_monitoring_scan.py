"""Regression tests for the narrowly bounded upstream flag check."""

import copy
import unittest

import check_monitoring_scan as gate


class ScannerTest(unittest.TestCase):
    """Only four non-sensitive upstream operator switches are allowed."""

    def setUp(self):
        """Create an isolated copy to catch unexpected mutations."""
        self.cm = {
            "kind": "ConfigMap",
            "metadata": {
                "name": "trivy-operator-config",
                "namespace": "monitoring",
            },
            "data": dict(gate.SWITCHES),
        }
        self.issue = {
            "ID": "KSV-0109",
            "Severity": "HIGH",
            "Message": gate.MESSAGE,
            "Query": "data.builtin.kubernetes.KSV0109.deny",
        }

    def test_only_flag_names(self):
        """Require exact values and a matching scanner report."""
        self.assertTrue(gate.is_operator_switches([self.cm], self.issue))
        for key in gate.SWITCHES:
            cm = copy.deepcopy(self.cm)
            cm["data"][key] = "changed"
            self.assertFalse(gate.is_operator_switches([cm], self.issue))
        self.assertFalse(
            gate.is_operator_switches([self.cm, self.cm], self.issue)
        )

    def test_detect_another_issue(self):
        """Changing the object, severity, check or matching keys must block."""
        for key, value in [
            ("ID", "KSV-0001"),
            ("Severity", "CRITICAL"),
            ("Message", gate.MESSAGE.replace("monitoring", "other")),
            ("Message", gate.MESSAGE.replace("}", ' , "PASSWORD"}')),
        ]:
            issue = {**self.issue, key: value}
            self.assertFalse(gate.is_operator_switches([self.cm], issue))
        self.cm["metadata"]["namespace"] = "other"
        self.assertFalse(gate.is_operator_switches([self.cm], self.issue))

    def test_empty_result_rejected(self):
        """Refuse a successful scanner exit with no Kubernetes analysis."""
        with self.assertRaises(ValueError):
            gate.check([], {"Results": []})
