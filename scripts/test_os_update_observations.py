import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest
from datetime import datetime, timedelta, timezone


WORKSPACE = os.environ.get("OS_UPDATES_TEST_WORKSPACE_ID")
SUBSCRIPTION = os.environ.get("OS_UPDATES_TEST_SUBSCRIPTION_ID")


@unittest.skipUnless(WORKSPACE and SUBSCRIPTION, "A read-only Log Analytics workspace is required")
class OsUpdateObservationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        workbook = json.loads(
            (Path(__file__).resolve().parents[1] / "terraform" / "workbooks" / "baremetal-fleet-health.json").read_text(
                encoding="utf-8"
            )
        )
        query = next(item["content"]["query"] for item in workbook["items"] if item["name"] == "osUpdateObservations")
        hosts = ("valid", "missing", "malformed", "spoof", "future", "wrongsource", "replay")
        inventory = ", ".join(f"'{host}', '/test/{host}'" for host in hosts)
        now = datetime.now(timezone.utc)
        recent = now - timedelta(minutes=1)
        old = now - timedelta(hours=1)

        def timestamp(value):
            return value.strftime("%Y-%m-%dT%H:%M:%SZ")

        def payload(host, observed):
            return json.dumps(
                {
                    "schema": "platform-os-updates-observation-v0",
                    "host": host,
                    "observed_at": timestamp(observed),
                    "scan": {"started_at": timestamp(observed), "cached_candidate_count": None},
                    "weekly": {"rollout_held": False},
                    "epoch": "fixture",
                    "sequence": 1,
                    "reboot_required": True,
                },
                separators=(",", ":"),
            )

        def row(at, source, computer, message):
            encoded = base64.b64encode(message.encode()).decode()
            return (
                f"datetime({timestamp(at)}),'local0','platform-os-updates',"
                f"'/test/{source}','{computer}','{encoded}'"
            )

        replay = payload("replay", old)
        rows = [
            row(recent, "valid", "valid", payload("valid", recent)),
            row(old, "malformed", "malformed", payload("malformed", old)),
            row(recent, "malformed", "malformed", "{broken"),
            row(recent, "spoof", "spoof", payload("another-host", recent)),
            row(recent, "future", "future", payload("future", now + timedelta(hours=1))),
            row(recent, "not-expected", "wrongsource", payload("wrongsource", recent)),
            row(old, "replay", "replay", replay),
            row(recent, "replay", "replay", replay),
        ]
        source = (
            "(datatable(TimeGenerated:datetime,Facility:string,ProcessName:string,"
            "_ResourceId:string,Computer:string,Raw:string) ["
            + ", ".join(rows)
            + "] | extend SyslogMessage=base64_decode_tostring(Raw))"
        )
        query = (
            query.replace("__OS_UPDATES_EXPECTED_SERVERS_KQL__", inventory)
            .replace("let LatestEvents = Syslog", f"let LatestEvents = {source}")
            .replace("\n", " ")
        )
        result = subprocess.run(
            [
                shutil.which("az") or "az",
                "monitor",
                "log-analytics",
                "query",
                "--subscription",
                SUBSCRIPTION,
                "--workspace",
                WORKSPACE,
                "--analytics-query",
                query,
                "-o",
                "json",
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        )
        cls.rows = {row["Server"]: row for row in json.loads(result.stdout)}

    def test_missing_and_invalid_records_are_not_observations(self):
        self.assertEqual(self.rows["missing"]["Observation"], "No matching record in 30 days")
        self.assertEqual(self.rows["wrongsource"]["Observation"], "No matching record in 30 days")
        for host in ("malformed", "spoof", "future"):
            self.assertEqual(self.rows[host]["Observation"], "Invalid or unrecognized record")

    def test_valid_and_replayed_reports_remain_unverified(self):
        for host in ("valid", "replay"):
            self.assertEqual(self.rows[host]["Observation"], "Unverified v0 record")
            self.assertEqual(self.rows[host]["CachedCandidates"], "Unknown")
        self.assertLess(self.rows["replay"]["ObservedAt"], self.rows["replay"]["EventTime"])

    def test_no_fixture_is_treated_as_update_health(self):
        self.assertEqual(len(self.rows), 7)
        for row in self.rows.values():
            for field in ("UpdateHealth", "SecurityAndPriority", "PendingAge", "RunOutcome"):
                self.assertEqual(row[field], "Unknown")


if __name__ == "__main__":
    unittest.main()
