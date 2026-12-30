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


if __name__ == "__main__":
    unittest.main()
