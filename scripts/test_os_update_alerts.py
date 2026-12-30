import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import unittest
from datetime import datetime, timedelta, timezone


WORKSPACE = os.environ.get("OS_UPDATES_TEST_WORKSPACE_ID")
SUBSCRIPTION = os.environ.get("OS_UPDATES_TEST_SUBSCRIPTION_ID")


@unittest.skipUnless(WORKSPACE and SUBSCRIPTION, "A read-only Log Analytics workspace is required")
class OsUpdateMissingAlertTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = (Path(__file__).resolve().parents[1] / "terraform" / "os_update_alerts.tf").read_text(
            encoding="utf-8"
        )
        query = re.search(r"query = <<-KQL\n(.*?)\n\s*KQL", source, re.DOTALL).group(1)
        hosts = (
            "valid", "failed", "missing", "stale", "replay", "recovered",
            "spoof", "wrongsource", "future", "skew", "badscan", "malformed",
            "invalidafter", "wrongversion", "badsequence",
        )
        inventory = ", ".join(f"'{host}', '/test/{host}'" for host in hosts)
        now = datetime.now(timezone.utc).replace(microsecond=0)

        def timestamp(value):
            return value.strftime("%Y-%m-%dT%H:%M:%SZ")

        def payload(host, observed, outcome="cached", started=None):
            return json.dumps(
                {
                    "schema": "platform-os-updates-observation-v0",
                    "host": host,
                    "observed_at": timestamp(observed),
                    "scan": {
                        "id": "a" * 32,
                        "started_at": timestamp(started or observed),
                        "outcome": outcome,
                    },
                    "epoch": "b" * 32,
                    "sequence": 1,
                },
                separators=(",", ":"),
            )

        def row(at, source_id, computer, message):
            encoded = base64.b64encode(message.encode()).decode()
            return f"datetime({timestamp(at)}),'local0','platform-os-updates','/test/{source_id}','{computer}','{encoded}'"

        recent = now - timedelta(minutes=5)
        stale = now - timedelta(hours=3, minutes=10)
        replay = payload("replay", stale)
        wrongversion = json.loads(payload("wrongversion", recent))
        wrongversion["schema"] = "platform-os-updates-observation-v1"
        badsequence = json.loads(payload("badsequence", recent))
        badsequence["sequence"] = "1"
        rows = [
            row(stale, "recovered", "recovered", payload("recovered", stale)),
            row(recent, "recovered", "recovered", payload("recovered", recent)),
            row(recent, "valid", "valid", payload("valid", recent)),
            row(recent, "failed", "failed", payload("failed", recent, "failed")),
            row(stale, "stale", "stale", payload("stale", stale)),
            row(stale, "replay", "replay", replay),
            row(recent, "replay", "replay", replay),
            row(recent, "spoof", "spoof", payload("another-host", recent)),
            row(recent, "not-expected", "wrongsource", payload("wrongsource", recent)),
            row(recent, "future", "future", payload("future", now + timedelta(minutes=6))),
            row(now, "skew", "skew", payload("skew", now + timedelta(minutes=4))),
            row(recent, "badscan", "badscan", payload("badscan", recent, started=now)),
            row(recent, "malformed", "malformed", "{broken"),
            row(recent, "invalidafter", "invalidafter", payload("invalidafter", recent)),
            row(now, "invalidafter", "invalidafter", "{broken"),
            row(recent, "wrongversion", "wrongversion", json.dumps(wrongversion)),
            row(recent, "badsequence", "badsequence", json.dumps(badsequence)),
        ]
        table = (
            "datatable(TimeGenerated:datetime,Facility:string,ProcessName:string,"
            "_ResourceId:string,Computer:string,Raw:string)"
        )
        empty = f"({table} [] | extend SyslogMessage=base64_decode_tostring(Raw))"
        query = query.replace("${local.os_updates_expected_servers_kql}", inventory)

        def run_query(data):
            statement = query.replace("let ValidObservations = Syslog", f"let ValidObservations = {data}")
            result = subprocess.run(
                [
                    shutil.which("az") or "az",
                    "monitor", "log-analytics", "query",
                    "--subscription", SUBSCRIPTION,
                    "--workspace", WORKSPACE,
                    "--analytics-query", statement.replace("\n", " "),
                    "-o", "json",
                ],
                capture_output=True,
                text=True,
                timeout=60,
            )
            if result.returncode:
                raise RuntimeError(result.stderr)
            return {row["Server"] for row in json.loads(result.stdout)}

        cls.missing = set(hosts)
        for offset in range(0, len(rows), 6):
            fixture = (
                f"({table} [{', '.join(rows[offset:offset + 6])}]"
                " | extend SyslogMessage=base64_decode_tostring(Raw))"
            )
            cls.missing &= run_query(fixture)
        cls.total_loss = run_query(empty)
        cls.hosts = set(hosts)

    def test_only_recent_matching_observations_prevent_missing(self):
        self.assertEqual(
            self.missing,
            {
                "missing", "stale", "replay", "spoof", "wrongsource",
                "future", "badscan", "malformed", "wrongversion", "badsequence",
            },
        )

    def test_total_data_loss_keeps_every_expected_host_alerting(self):
        self.assertEqual(self.total_loss, self.hosts)


@unittest.skipUnless(WORKSPACE and SUBSCRIPTION, "A read-only Log Analytics workspace is required")
class OsUpdateScanFailureAlertTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = (Path(__file__).resolve().parents[1] / "terraform" / "os_update_alerts.tf").read_text(
            encoding="utf-8"
        )
        query = re.findall(r"query = <<-KQL\n(.*?)\n\s*KQL", source, re.DOTALL)[1]
        hosts = (
            "failure", "recovered", "replay", "expired", "tie",
            "spoof", "invalidafter", "wrongsource", "future", "cached", "oldfailure",
        )
        inventory = ", ".join(f"'{host}', '/test/{host}'" for host in hosts)
        now = datetime.now(timezone.utc).replace(microsecond=0)

        def timestamp(value):
            return value.strftime("%Y-%m-%dT%H:%M:%SZ")

        def payload(host, observed, outcome):
            return json.dumps(
                {
                    "schema": "platform-os-updates-observation-v0",
                    "host": host,
                    "observed_at": timestamp(observed),
                    "scan": {"id": "a" * 32, "started_at": timestamp(observed), "outcome": outcome},
                    "epoch": "b" * 32,
                    "sequence": 1,
                },
                separators=(",", ":"),
            )

        def row(at, source_id, computer, message):
            encoded = base64.b64encode(message.encode()).decode()
            return f"datetime({timestamp(at)}),'local0','platform-os-updates','/test/{source_id}','{computer}','{encoded}'"

        recent = now - timedelta(minutes=5)
        older = now - timedelta(hours=1)
        old_failure = now - timedelta(hours=47, minutes=50)
        expired = now - timedelta(hours=49)
        rows = {
            "failure": [
                row(older, "failure", "failure", payload("failure", older, "cached")),
                row(recent, "failure", "failure", payload("failure", recent, "failed")),
            ],
            "recovered": [
                row(older, "recovered", "recovered", payload("recovered", older, "failed")),
                row(recent, "recovered", "recovered", payload("recovered", recent, "cached")),
            ],
            "replay": [
                row(older, "replay", "replay", payload("replay", older, "cached")),
                row(recent, "replay", "replay", payload("replay", recent, "failed")),
                row(now, "replay", "replay", payload("replay", older, "cached")),
            ],
            "expired": [row(now, "expired", "expired", payload("expired", expired, "failed"))],
            "tie": [
                row(recent, "tie", "tie", payload("tie", recent, "failed")),
                row(recent, "tie", "tie", payload("tie", recent, "cached")),
            ],
            "spoof": [row(recent, "spoof", "spoof", payload("other-host", recent, "failed"))],
            "invalidafter": [
                row(recent, "invalidafter", "invalidafter", payload("invalidafter", recent, "failed")),
                row(now, "invalidafter", "invalidafter", "{broken"),
            ],
            "wrongsource": [row(recent, "other-source", "wrongsource", payload("wrongsource", recent, "failed"))],
            "future": [row(now, "future", "future", payload("future", now + timedelta(minutes=6), "failed"))],
            "cached": [row(recent, "cached", "cached", payload("cached", recent, "cached"))],
            "oldfailure": [row(old_failure, "oldfailure", "oldfailure", payload("oldfailure", old_failure, "failed"))],
        }
        table = (
            "datatable(TimeGenerated:datetime,Facility:string,ProcessName:string,"
            "_ResourceId:string,Computer:string,Raw:string)"
        )
        query = query.replace("${local.os_updates_expected_servers_kql}", inventory)
        cls.failed = set()
        for offset in range(0, len(hosts), 2):
            batch = [entry for host in hosts[offset:offset + 2] for entry in rows[host]]
            fixture = f"({table} [{', '.join(batch)}] | extend SyslogMessage=base64_decode_tostring(Raw))"
            statement = query.replace("let ValidObservations = materialize(Syslog", f"let ValidObservations = materialize({fixture}")
            result = subprocess.run(
                [
                    shutil.which("az") or "az",
                    "monitor", "log-analytics", "query",
                    "--subscription", SUBSCRIPTION,
                    "--workspace", WORKSPACE,
                    "--analytics-query", statement.replace("\n", " "),
                    "-o", "json",
                ],
                capture_output=True,
                text=True,
                timeout=60,
            )
            if result.returncode:
                raise RuntimeError(result.stderr)
            cls.failed.update(row["Server"] for row in json.loads(result.stdout))

    def test_latest_valid_failure_and_ties_alert(self):
        self.assertEqual(self.failed, {"failure", "replay", "tie", "invalidafter", "oldfailure"})

    def test_expiry_does_not_claim_scan_recovery(self):
        self.assertNotIn("expired", self.failed)
        self.assertNotIn("recovered", self.failed)


if __name__ == "__main__":
    unittest.main()
