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

        def unknown_series(host, ages, first_sequence=1, epoch="a" * 32):
            return [
                row(host, unknown(host, age, sequence=sequence, epoch=epoch), age)
                for sequence, age in enumerate(ages, first_sequence)
            ]

        rows.update({
            "unknown_spanning": unknown_series("unknown_spanning", [185, 125, 65, 5]),
            "unknown_two_samples": unknown_series("unknown_two_samples", [185, 5]),
            "unknown_short": unknown_series("unknown_short", [184, 124, 64, 5]),
            "unknown_gap": unknown_series("unknown_gap", [186, 5]),
            "unknown_stopped": unknown_series("unknown_stopped", [400, 340, 280, 220]),
            "unknown_partial_null": [
                row("unknown_partial_null", event("unknown_partial_null", age, sequence, pending_26h_count=None), age)
                for sequence, age in enumerate([185, 125, 65, 5], 1)
            ],
            "unknown_partial_mid": (
                unknown_series("unknown_partial_mid", [185, 125])
                + [row("unknown_partial_mid", event("unknown_partial_mid", 65, 3, pending_26h_count=None), 65)]
                + unknown_series("unknown_partial_mid", [5], first_sequence=4)
            ),
            "unknown_partial_latest": (
                unknown_series("unknown_partial_latest", [185, 125, 65, 5])
                + [row("unknown_partial_latest", event("unknown_partial_latest", 1, 5, pending_26h_count=None), 1)]
            ),
            "unknown_replay_partial": (
                unknown_series("unknown_replay_partial", [185, 125, 65, 5], first_sequence=2)
                + [row("unknown_replay_partial", event("unknown_replay_partial", 245, 1, pending_26h_count=None), 1)]
            ),
            "unknown_delayed_partial": (
                unknown_series("unknown_delayed_partial", [185, 125])
                + unknown_series("unknown_delayed_partial", [5], first_sequence=4)
                + [row("unknown_delayed_partial", event("unknown_delayed_partial", 65, 3, pending_26h_count=None), 1)]
            ),
            "unknown_delayed_bridge": [
                row("unknown_delayed_bridge", unknown("unknown_delayed_bridge", 245, 1), 245),
                row("unknown_delayed_bridge", unknown("unknown_delayed_bridge", 5, 3), 5),
                row("unknown_delayed_bridge", unknown("unknown_delayed_bridge", 125, 2), 1),
            ],
            "unknown_malformed_after": (
                unknown_series("unknown_malformed_after", [185, 125, 65, 5])
                + [row("unknown_malformed_after", "{broken", 1)]
            ),
            "unknown_epoch_reset": (
                unknown_series("unknown_epoch_reset", [185, 125, 65, 5])
                + unknown_series("unknown_epoch_reset", [1], epoch="b" * 32)
            ),
            "unknown_interleaved_epoch": (
                unknown_series("unknown_interleaved_epoch", [185, 125, 5])
                + [row("unknown_interleaved_epoch", event("unknown_interleaved_epoch", 65, 1, epoch="b" * 32), 65)]
            ),
            "unknown_invalid_epoch_old": (
                unknown_series("unknown_invalid_epoch_old", [185, 125, 65, 5])
                + [row("unknown_invalid_epoch_old", event("unknown_invalid_epoch_old", 240, 1, epoch="b" * 32, observed_at=None), 240)]
            ),
            "unknown_invalid_epoch_recent": (
                unknown_series("unknown_invalid_epoch_recent", [185, 125, 65, 5])
                + [row("unknown_invalid_epoch_recent", event("unknown_invalid_epoch_recent", 1, 1, epoch="b" * 32, observed_at=None), 1)]
            ),
            "unknown_future_epoch_recent": (
                unknown_series("unknown_future_epoch_recent", [185, 125, 65, 5])
                + [row("unknown_future_epoch_recent", event("unknown_future_epoch_recent", -60, 1, epoch="b" * 32), 1)]
            ),
            "unknown_invalid_epoch_replayed": (
                unknown_series("unknown_invalid_epoch_replayed", [185, 125, 65, 5])
                + [row("unknown_invalid_epoch_replayed", event("unknown_invalid_epoch_replayed", 240, 1, epoch="b" * 32, observed_at=None), age) for age in (240, 1)]
            ),
            "unknown_expired_invalid_replay": (
                unknown_series("unknown_expired_invalid_replay", [400, 340, 280, 220])
                + [row("unknown_expired_invalid_replay", event("unknown_expired_invalid_replay", 240, 1, epoch="b" * 32, observed_at=None), 1)]
            ),
            "positive_invalid_epoch_old": [
                row("positive_invalid_epoch_old", event("positive_invalid_epoch_old", 240, 1, epoch="b" * 32, observed_at=None), 240),
                row("positive_invalid_epoch_old", event("positive_invalid_epoch_old", 5), 5),
            ],
            "positive_invalid_epoch_recent": [
                row("positive_invalid_epoch_recent", event("positive_invalid_epoch_recent", 65), 65),
                row("positive_invalid_epoch_recent", event("positive_invalid_epoch_recent", 1, 1, epoch="b" * 32, observed_at=None), 1),
            ],
            "positive_expired_invalid_replay": [
                row("positive_expired_invalid_replay", event("positive_expired_invalid_replay", 220), 220),
                row("positive_expired_invalid_replay", event("positive_expired_invalid_replay", 1, 1, epoch="b" * 32, observed_at=None), 1),
            ],
            "positive_future_epoch": [
                row("positive_future_epoch", event("positive_future_epoch", 65), 65),
                row("positive_future_epoch", event("positive_future_epoch", -60, 1, epoch="b" * 32), 1),
            ],
            "unknown_conflict": (
                unknown_series("unknown_conflict", [185, 125, 65, 5])
                + [row("unknown_conflict", unknown("unknown_conflict", 65, 3, metadata_updated_at=None), 1)]
            ),
            "unknown_replay_only": [
                row("unknown_replay_only", unknown("unknown_replay_only", 185, 1), age)
                for age in [185, 65, 1]
            ],
        })
        hosts = tuple(rows)
        table = (
            "datatable(TimeGenerated:datetime,Facility:string,ProcessName:string,"
            "_ResourceId:string,Computer:string,Raw:string)"
        )
        query = query.replace("now()", f"datetime({timestamp(now)})")
        query = re.sub(r"ago\((\d+[mhd])\)", lambda m: f"(datetime({timestamp(now)}) - {m.group(1)})", query)
        alert_source = (Path(__file__).resolve().parents[1] / "terraform" / "os_update_alerts.tf").read_text(
            encoding="utf-8"
        )
        alert_block = alert_source.split('"os_update_security_observation_missing" {', 1)[1]
        alert_expression = re.search(r'query = ("(?:\\.|[^"\\])*")', alert_block).group(1)
        alert_suffix = json.loads(alert_expression).removeprefix("${local.os_updates_security_query}")
        cls.results = {}
        cls.alerts = {}
        for offset in range(0, len(hosts), 10):
            selected = hosts[offset:offset + 10]
            inventory = ", ".join(f"'{host}', '/test/{host}'" for host in selected)
            batch = [entry for host in selected for entry in rows[host]]
            fixture = f"({table} [{', '.join(batch)}] | extend SyslogMessage=base64_decode_tostring(Raw))"
            statement = query.replace("__OS_UPDATES_EXPECTED_SERVERS_KQL__", inventory)
            statement = statement.replace("materialize(Syslog", f"materialize({fixture}")
            def execute(text):
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".json", delete=False) as body:
                    json.dump({"query": text}, body)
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
                return [
                    {name: str(value) for name, value in zip(columns, values)}
                    for values in table_result["rows"]
                ]

            cls.results.update(
                (item["Server"], item) for item in execute(statement) if item["Server"] in selected
            )
            cls.alerts.update(
                (item["Server"], item["AlertCondition"])
                for item in execute(statement + alert_suffix)
                if item["Server"] in selected
            )

    def test_partial_positives_and_unknown_are_bounded(self):
        expected = {"positive", "unknown", "zero_esm_change", "age_zero", "duplicate", "replay", "late_old_zero", "invalid_after", "invalid_replay_old_first", "invalid_replay_new_first", "tie_replay_low", "tie_replay_high", "positive_invalid_epoch_old", "positive_invalid_epoch_recent", "positive_future_epoch"}
        self.assertEqual({host for host, row in self.results.items() if row["AgeSignal"] == "True"}, expected)
        self.assertEqual(self.results["unknown"]["CurrentObservation"], "Unknown")
        for host in ("tie_replay_low", "tie_replay_high"):
            self.assertEqual(self.results[host]["CurrentObservation"], "Unknown or conflicting")
        for host in ("invalid_replay_old_first", "invalid_replay_new_first"):
            self.assertEqual(self.results[host]["CurrentObservation"], "Unknown or conflicting")
        self.assertEqual(self.results["zero"]["SignalState"], "Scoped zero; not recovery")
        self.assertEqual(self.results["stale_unknown"]["SignalState"], "Positive expired; unknown")
        self.assertEqual(self.results["expired"]["SignalState"], "Positive expired; unknown")
        self.assertEqual(self.results["positive_expired_invalid_replay"]["AgeSignal"], "False")

    def test_freshness_is_independent_of_positive_and_basic_stream(self):
        expected = {
            "positive", "unknown", "zero", "zero_then_unknown", "zero_esm_change", "age_zero", "duplicate", "replay",
            "late_old_zero", "epoch_reset", "epoch_then_invalid", "stale_unknown", "invalid_after", "tie_replay_low", "tie_replay_high",
            "invalid_replay_old_first", "invalid_replay_new_first",
            "new_epoch_conflict_old", "new_epoch_conflict_new",
            "unknown_only", "unknown_future_metadata",
            "unknown_spanning", "unknown_two_samples", "unknown_short", "unknown_gap",
            "unknown_partial_null", "unknown_partial_mid", "unknown_partial_latest",
            "unknown_replay_partial", "unknown_delayed_partial", "unknown_malformed_after",
            "unknown_delayed_bridge", "unknown_epoch_reset", "unknown_interleaved_epoch", "unknown_invalid_epoch_old",
            "unknown_invalid_epoch_recent", "unknown_future_epoch_recent", "unknown_invalid_epoch_replayed",
            "positive_invalid_epoch_old", "positive_invalid_epoch_recent", "positive_future_epoch",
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

    def test_persistent_unknown_uses_original_order_and_separate_freshness(self):
        expected = {
            "unknown_spanning", "unknown_two_samples", "unknown_replay_partial", "unknown_delayed_bridge",
            "unknown_malformed_after", "unknown_invalid_epoch_old", "unknown_invalid_epoch_recent",
            "unknown_future_epoch_recent", "unknown_invalid_epoch_replayed",
        }
        self.assertEqual({host for host, row in self.results.items() if row["PersistentUnknown"] == "True"}, expected)
        for host in ("unknown_stopped", "unknown_conflict", "unknown_replay_only", "unknown_expired_invalid_replay", "missing"):
            self.assertEqual(self.results[host]["StreamFresh"], "False")
            self.assertEqual(self.results[host]["PersistentUnknown"], "False")
        for host in ("unknown_partial_null", "unknown_partial_mid", "unknown_partial_latest", "unknown_delayed_partial", "unknown_interleaved_epoch"):
            self.assertEqual(self.results[host]["StreamFresh"], "True")
            self.assertEqual(self.results[host]["PersistentUnknown"], "False")
        for host in expected:
            self.assertEqual(self.alerts[host], "ReportedUnknown")
        for host in ("unknown_stopped", "unknown_conflict", "unknown_replay_only", "unknown_expired_invalid_replay", "missing"):
            self.assertEqual(self.alerts[host], "Missing")
        for host in ("unknown_partial_null", "unknown_partial_mid", "unknown_partial_latest", "unknown_delayed_partial", "unknown_interleaved_epoch"):
            self.assertNotIn(host, self.alerts)


if __name__ == "__main__":
    unittest.main()
