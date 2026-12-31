import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone


WORKSPACE = os.environ.get("OS_UPDATES_TEST_WORKSPACE_ID")
SUBSCRIPTION = os.environ.get("OS_UPDATES_TEST_SUBSCRIPTION_ID")


@unittest.skipUnless(WORKSPACE and SUBSCRIPTION, "A read-only Log Analytics workspace is required")
class SecurityObservationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        query = (
            Path(__file__).resolve().parents[1] / "terraform" / "queries" / "os_update_security.kql"
        ).read_text(encoding="utf-8")
        now = datetime.now(timezone.utc).replace(microsecond=0)

        def timestamp(value):
            return value.strftime("%Y-%m-%dT%H:%M:%SZ")

        def event(host, age=5, sequence=1, **changes):
            observed = now - timedelta(minutes=age)
            data = {
                "schema": "platform-os-updates-security-v0",
                "host": host,
                "epoch": "a" * 32,
                "sequence": sequence,
                "observed_at": timestamp(observed),
                "status": "partial",
                "severity": "unknown",
                "pending_count": 1,
                "pending_26h_count": 1,
                "esm_pending_count": 0,
                "esm_sources": "not_visible",
                "metadata_updated_at": timestamp(observed - timedelta(hours=1)),
            }
            data.update(changes)
            return json.dumps(data, separators=(",", ":"))

        def unknown(host, age=5, sequence=2, **changes):
            return event(
                host, age, sequence, status="unknown", pending_count=None,
                pending_26h_count=None, esm_pending_count=None, esm_sources="unknown", **changes
            )

        def row(host, message, age=5, source=None, computer=None):
            encoded = base64.b64encode(message.encode()).decode()
            return (
                f"datetime({timestamp(now - timedelta(minutes=age))}),'local0',"
                f"'platform-os-updates-security','/test/{source or host}',"
                f"'{computer or host}','{encoded}'"
            )

        zero = {"pending_count": 0, "pending_26h_count": 0}
        rows = {
            "positive": [row("positive", event("positive"))],
            "unknown": [
                row("unknown", event("unknown", 65), 65),
                row("unknown", unknown("unknown"), 5),
            ],
            "zero": [
                row("zero", event("zero", 65), 65),
                row("zero", event("zero", sequence=2, **zero)),
            ],
            "zero_then_unknown": [
                row("zero_then_unknown", event("zero_then_unknown", 125), 125),
                row("zero_then_unknown", event("zero_then_unknown", 65, sequence=2, **zero), 65),
                row("zero_then_unknown", unknown("zero_then_unknown", sequence=3)),
            ],
            "zero_esm_change": [
                row("zero_esm_change", event("zero_esm_change", 65), 65),
                row("zero_esm_change", event("zero_esm_change", sequence=2, esm_sources="visible", **zero)),
            ],
            "age_zero": [
                row("age_zero", event("age_zero", 65), 65),
                row("age_zero", event("age_zero", sequence=2, pending_26h_count=0)),
            ],
            "conflict": [
                row("conflict", event("conflict")),
                row("conflict", event("conflict", pending_26h_count=0)),
            ],
            "conflict_replay_old": [
                row("conflict_replay_old", event("conflict_replay_old", 65), 65),
                row("conflict_replay_old", unknown("conflict_replay_old", 125), 1),
                row("conflict_replay_old", unknown("conflict_replay_old", 5), 2),
            ],
            "conflict_replay_new": [
                row("conflict_replay_new", event("conflict_replay_new", 65), 65),
                row("conflict_replay_new", unknown("conflict_replay_new", 125), 2),
                row("conflict_replay_new", unknown("conflict_replay_new", 5), 1),
            ],
            "new_epoch_conflict_old": [
                row("new_epoch_conflict_old", event("new_epoch_conflict_old", 65), 65),
                row("new_epoch_conflict_old", unknown("new_epoch_conflict_old", 125, epoch="b" * 32), 1),
                row("new_epoch_conflict_old", unknown("new_epoch_conflict_old", 5, epoch="b" * 32), 2),
            ],
            "new_epoch_conflict_new": [
                row("new_epoch_conflict_new", event("new_epoch_conflict_new", 65), 65),
                row("new_epoch_conflict_new", unknown("new_epoch_conflict_new", 125, epoch="b" * 32), 2),
                row("new_epoch_conflict_new", unknown("new_epoch_conflict_new", 5, epoch="b" * 32), 1),
            ],
            "duplicate": [row("duplicate", event("duplicate"))] * 2,
            "replay": [
                row("replay", event("replay", 65), 65),
                row("replay", unknown("replay"), 5),
                row("replay", event("replay", 65), 1),
            ],
            "late_old_zero": [
                row("late_old_zero", event("late_old_zero", 65, sequence=1, **zero), 1),
                row("late_old_zero", event("late_old_zero", 5, sequence=2), 5),
            ],
            "epoch_reset": [
                row("epoch_reset", event("epoch_reset", 65), 65),
                row("epoch_reset", unknown("epoch_reset", epoch="b" * 32)),
            ],
            "epoch_then_invalid": [
                row("epoch_then_invalid", event("epoch_then_invalid", 125), 125),
                row("epoch_then_invalid", unknown("epoch_then_invalid", 65, epoch="b" * 32), 65),
                row("epoch_then_invalid", "{broken", 1),
            ],
            "sequence_reset": [
                row("sequence_reset", event("sequence_reset", 65, sequence=5), 65),
                row("sequence_reset", unknown("sequence_reset", sequence=1)),
            ],
            "sequence_then_invalid": [
                row("sequence_then_invalid", event("sequence_then_invalid", 125, sequence=5), 125),
                row("sequence_then_invalid", unknown("sequence_then_invalid", 65, sequence=1), 65),
                row("sequence_then_invalid", "{broken", 1),
            ],
            "sequence_corruption": [
                row("sequence_corruption", event("sequence_corruption", 125, sequence=5), 125),
                row("sequence_corruption", event("sequence_corruption", 65, sequence=2, **zero), 65),
                row("sequence_corruption", unknown("sequence_corruption", sequence=6)),
            ],
            "expired": [row("expired", event("expired", 181), 181)],
            "stale_unknown": [
                row("stale_unknown", event("stale_unknown", 181), 181),
                row("stale_unknown", unknown("stale_unknown"), 5),
            ],
            "beyond_48h": [row("beyond_48h", event("beyond_48h", 2940), 1)],
            "future": [row("future", event("future", age=-6), 0)],
            "invalid_counts": [row("invalid_counts", event("invalid_counts", pending_26h_count=2))],
            "string_count": [row("string_count", event("string_count", pending_count="1"))],
            "old_metadata": [
                row("old_metadata", event("old_metadata", metadata_updated_at=timestamp(now - timedelta(hours=49))))
            ],
            "invalid_after": [
                row("invalid_after", event("invalid_after", 65), 65),
                row("invalid_after", "{broken", 1),
            ],
            "invalid_replay_old_first": [
                row("invalid_replay_old_first", "{broken", 65),
                row("invalid_replay_old_first", event("invalid_replay_old_first"), 5),
                row("invalid_replay_old_first", "{broken", 1),
            ],
            "invalid_replay_new_first": [
                row("invalid_replay_new_first", "{broken", 1),
                row("invalid_replay_new_first", event("invalid_replay_new_first"), 5),
                row("invalid_replay_new_first", "{broken", 65),
            ],
            "tied": [
                row("tied", event("tied", sequence=1)),
                row("tied", event("tied", sequence=2, **zero)),
            ],
            "tie_replay_low": [
                row("tie_replay_low", event("tie_replay_low", 65), 65),
                row("tie_replay_low", unknown("tie_replay_low", sequence=2), 1),
                row("tie_replay_low", unknown("tie_replay_low", sequence=3), 2),
            ],
            "tie_replay_high": [
                row("tie_replay_high", event("tie_replay_high", 65), 65),
                row("tie_replay_high", unknown("tie_replay_high", sequence=2), 2),
                row("tie_replay_high", unknown("tie_replay_high", sequence=3), 1),
            ],
            "spoof": [row("spoof", event("another-host"))],
            "wrongsource": [row("wrongsource", event("wrongsource"), source="another-host")],
            "wrongcomputer": [row("wrongcomputer", event("wrongcomputer"), computer="another-host")],
            "unknown_only": [row("unknown_only", unknown("unknown_only"))],
            "unknown_bad_metadata": [
                row("unknown_bad_metadata", unknown("unknown_bad_metadata", metadata_updated_at="invalid"))
            ],
            "unknown_future_metadata": [
                row("unknown_future_metadata", unknown("unknown_future_metadata", metadata_updated_at=timestamp(now + timedelta(hours=1))))
            ],
            "missing": [],
        }
        hosts = tuple(rows)
        table = (
            "datatable(TimeGenerated:datetime,Facility:string,ProcessName:string,"
            "_ResourceId:string,Computer:string,Raw:string)"
        )
        query = query.replace("now()", f"datetime({timestamp(now)})")
        query = re.sub(r"ago\((\d+[mhd])\)", lambda m: f"(datetime({timestamp(now)}) - {m.group(1)})", query)
        cls.results = {}
        for offset in range(0, len(hosts), 10):
            selected = hosts[offset:offset + 10]
            inventory = ", ".join(f"'{host}', '/test/{host}'" for host in selected)
            batch = [entry for host in selected for entry in rows[host]]
            fixture = f"({table} [{', '.join(batch)}] | extend SyslogMessage=base64_decode_tostring(Raw))"
            statement = query.replace("__OS_UPDATES_EXPECTED_SERVERS_KQL__", inventory)
            statement = statement.replace("materialize(Syslog", f"materialize({fixture}")
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".json", delete=False) as body:
                json.dump({"query": statement}, body)
                body_path = Path(body.name)
            try:
                result = subprocess.run(
                    [
                        shutil.which("az") or "az", "rest", "--method", "post",
                        "--subscription", SUBSCRIPTION, "--resource", "https://api.loganalytics.io",
                        "--url", f"https://api.loganalytics.io/v1/workspaces/{WORKSPACE}/query",
                        "--body", f"@{body_path}", "-o", "json",
                    ],
                    capture_output=True, text=True, timeout=60,
                )
            finally:
                body_path.unlink()
            if result.returncode:
                raise RuntimeError(result.stderr)
            table_result = json.loads(result.stdout)["tables"][0]
            columns = [column["name"] for column in table_result["columns"]]
            cls.results.update(
                (item["Server"], item)
                for values in table_result["rows"]
                if (item := {name: str(value) for name, value in zip(columns, values)})["Server"] in selected
            )

    def test_partial_positives_and_unknown_are_bounded(self):
        expected = {"positive", "unknown", "zero_esm_change", "age_zero", "duplicate", "replay", "late_old_zero", "invalid_after", "invalid_replay_old_first", "invalid_replay_new_first", "tie_replay_low", "tie_replay_high"}
        self.assertEqual({host for host, row in self.results.items() if row["AgeSignal"] == "True"}, expected)
        self.assertEqual(self.results["unknown"]["CurrentObservation"], "Unknown")
        for host in ("tie_replay_low", "tie_replay_high"):
            self.assertEqual(self.results[host]["CurrentObservation"], "Unknown or conflicting")
        for host in ("invalid_replay_old_first", "invalid_replay_new_first"):
            self.assertEqual(self.results[host]["CurrentObservation"], "Unknown or conflicting")
        self.assertEqual(self.results["zero"]["SignalState"], "Scoped zero; not recovery")
        self.assertEqual(self.results["stale_unknown"]["SignalState"], "Positive expired; unknown")
        self.assertEqual(self.results["expired"]["SignalState"], "Positive expired; unknown")

    def test_freshness_is_independent_of_positive_and_basic_stream(self):
        expected = {
            "positive", "unknown", "zero", "zero_then_unknown", "zero_esm_change", "age_zero", "duplicate", "replay",
            "late_old_zero", "epoch_reset", "epoch_then_invalid", "stale_unknown", "invalid_after", "tie_replay_low", "tie_replay_high",
            "invalid_replay_old_first", "invalid_replay_new_first",
            "new_epoch_conflict_old", "new_epoch_conflict_new",
            "unknown_only", "unknown_future_metadata",
        }
        self.assertEqual({host for host, row in self.results.items() if row["StreamFresh"] == "True"}, expected)
        self.assertEqual(self.results["missing"]["CurrentObservation"], "Missing")
        self.assertEqual(self.results["unknown_only"]["CurrentObservation"], "Unknown")
        self.assertEqual(self.results["unknown_future_metadata"]["CurrentObservation"], "Unknown")
        for host in ("conflict", "future", "invalid_counts", "string_count", "old_metadata", "spoof", "unknown_bad_metadata"):
            self.assertNotEqual(self.results[host]["CurrentObservation"], "Partial")

    def test_identity_resets_and_conflicts_are_unknown(self):
        for host in ("conflict", "conflict_replay_old", "conflict_replay_new", "new_epoch_conflict_old", "new_epoch_conflict_new", "epoch_reset", "epoch_then_invalid", "sequence_reset", "sequence_then_invalid", "sequence_corruption", "tied"):
            self.assertEqual(self.results[host]["AgeSignal"], "False")
        for host in ("conflict", "sequence_reset", "sequence_corruption", "tied"):
            self.assertNotEqual(self.results[host]["CurrentObservation"], "Partial")
        self.assertNotEqual(self.results["sequence_corruption"]["SignalState"], "Scoped zero; not recovery")
        for field in ("AgeSignal", "StreamFresh", "CurrentObservation"):
            self.assertEqual(self.results["conflict_replay_old"][field], self.results["conflict_replay_new"][field])
            self.assertEqual(self.results["new_epoch_conflict_old"][field], self.results["new_epoch_conflict_new"][field])


if __name__ == "__main__":
    unittest.main()
