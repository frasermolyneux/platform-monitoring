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
class SampledSafeUpgradeAgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        query = (
            Path(__file__).resolve().parents[1]
            / "terraform"
            / "queries"
            / "os_update_sampled_safe_age.kql"
        ).read_text(encoding="utf-8")
        now = datetime.now(timezone.utc).replace(microsecond=0)

        def timestamp(value):
            return value.strftime("%Y-%m-%dT%H:%M:%SZ")

        def event(
            host,
            sample_age_minutes=5,
            oldest_age_seconds=9 * 86400,
            sequence=1,
            epoch="a" * 32,
            status="partial",
            selected=1,
            unverified=0,
            metadata_age_hours=1,
            observed_offset_minutes=0,
            **changes,
        ):
            sampled_at = now - timedelta(minutes=sample_age_minutes)
            sample = {
                "status": status,
                "metadata_updated_at": timestamp(
                    sampled_at - timedelta(hours=metadata_age_hours)
                ),
                "selected_count": selected,
                "unverified_count": unverified,
                "oldest_since": (
                    timestamp(sampled_at - timedelta(seconds=oldest_age_seconds))
                    if oldest_age_seconds is not None
                    else None
                ),
            }
            if status == "unknown":
                sample.update(
                    metadata_updated_at=None,
                    selected_count=None,
                    unverified_count=None,
                    oldest_since=None,
                )
            data = {
                "schema": "platform-os-updates-sampled-v0",
                "host": host,
                "epoch": epoch,
                "sequence": sequence,
                "sampled_at": timestamp(sampled_at),
                "observed_at": timestamp(
                    sampled_at + timedelta(minutes=observed_offset_minutes)
                ),
                "os": {
                    "id": "ubuntu",
                    "version_id": "26.04",
                    "codename": "resolute",
                    "architecture": "amd64",
                },
                "sampled_safe_upgrades": sample,
            }
            data.update(changes)
            return json.dumps(data, separators=(",", ":"))

        def row(host, message, sample_age_minutes=5, source=None, computer=None):
            encoded = base64.b64encode(message.encode()).decode()
            return (
                f"datetime({timestamp(now - timedelta(minutes=sample_age_minutes))}),"
                f"'local0','platform-os-updates-age','/test/{source or host}',"
                f"'{computer or host}','{encoded}'"
            )

        rows = {
            "overdue": [row("overdue", event("overdue", oldest_age_seconds=8 * 86400 + 1))],
            "threshold_exact": [
                row("threshold_exact", event("threshold_exact", oldest_age_seconds=8 * 86400))
            ],
            "below_threshold": [
                row("below_threshold", event("below_threshold", oldest_age_seconds=8 * 86400 - 1))
            ],
            "zero": [
                row("zero", event("zero", oldest_age_seconds=None, selected=0, unverified=0))
            ],
            "unverified": [
                row(
                    "unverified",
                    event("unverified", oldest_age_seconds=None, selected=1, unverified=1),
                )
            ],
            "unknown": [row("unknown", event("unknown", status="unknown"))],
            "unknown_after_positive": [
                row(
                    "unknown_after_positive",
                    event("unknown_after_positive", sample_age_minutes=65, sequence=1),
                    65,
                ),
                row(
                    "unknown_after_positive",
                    event(
                        "unknown_after_positive",
                        sequence=2,
                        status="unknown",
                        oldest_age_seconds=None,
                        selected=None,
                        unverified=None,
                    ),
                ),
            ],
            "young_after_positive": [
                row(
                    "young_after_positive",
                    event("young_after_positive", sample_age_minutes=65, sequence=1),
                    65,
                ),
                row(
                    "young_after_positive",
                    event("young_after_positive", sequence=2, oldest_age_seconds=2 * 86400),
                ),
            ],
            "stale": [
                row(
                    "stale",
                    event("stale", sample_age_minutes=31 * 60, oldest_age_seconds=12 * 86400),
                    31 * 60,
                )
            ],
            "expired_replay": [
                row(
                    "expired_replay",
                    event("expired_replay", sample_age_minutes=31 * 60),
                    1,
                )
            ],
            "malformed_after": [
                row("malformed_after", event("malformed_after", sample_age_minutes=65), 65),
                row("malformed_after", "{broken", 1),
            ],
            "replay": [
                row("replay", event("replay", sample_age_minutes=65, sequence=1), 65),
                row("replay", event("replay", sequence=2, oldest_age_seconds=86400)),
                row("replay", event("replay", sample_age_minutes=65, sequence=1), 1),
            ],
            "conflict": [
                row("conflict", event("conflict")),
                row("conflict", event("conflict", oldest_age_seconds=86400)),
            ],
            "sequence_regression": [
                row("sequence_regression", event("sequence_regression", sequence=1)),
                row(
                    "sequence_regression",
                    event("sequence_regression", sample_age_minutes=65, sequence=2),
                    65,
                ),
            ],
            "epoch_reset": [
                row("epoch_reset", event("epoch_reset", sample_age_minutes=65, sequence=77), 65),
                row(
                    "epoch_reset",
                    event("epoch_reset", sequence=1, epoch="b" * 32, oldest_age_seconds=86400),
                ),
            ],
            "unorderable_epoch": [
                row("unorderable_epoch", event("unorderable_epoch", sequence=77)),
                row(
                    "unorderable_epoch",
                    event(
                        "unorderable_epoch",
                        sample_age_minutes=6,
                        sequence=1,
                        epoch="b" * 32,
                        oldest_age_seconds=86400,
                    ),
                    6,
                ),
            ],
            "spoof": [
                row("spoof", event("another-host")),
            ],
            "wrongcomputer": [
                row("wrongcomputer", event("wrongcomputer"), computer="another-host"),
            ],
            "wrongsource": [
                row("wrongsource", event("wrongsource"), source="another-host"),
            ],
            "future": [
                row("future", event("future", sample_age_minutes=-6), 1),
            ],
            "old_metadata": [
                row("old_metadata", event("old_metadata", metadata_age_hours=49)),
            ],
            "invalid_oldest": [
                row(
                    "invalid_oldest",
                    event("invalid_oldest", oldest_age_seconds=None, selected=1, unverified=0),
                )
            ],
            "timestamp_skew": [
                row(
                    "timestamp_skew",
                    event("timestamp_skew", observed_offset_minutes=6),
                )
            ],
            "missing": [],
        }
        hosts = tuple(rows)
        table = (
            "datatable(TimeGenerated:datetime,Facility:string,ProcessName:string,"
            "_ResourceId:string,Computer:string,Raw:string)"
        )
        query = query.replace("now()", f"datetime({timestamp(now)})")
        query = re.sub(
            r"ago\((\d+[mhd])\)",
            lambda match: f"(datetime({timestamp(now)}) - {match.group(1)})",
            query,
        )

        def execute(statement):
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", suffix=".json", delete=False
            ) as body:
                json.dump({"query": statement}, body)
                body_path = Path(body.name)
            try:
                result = subprocess.run(
                    [
                        shutil.which("az") or "az",
                        "rest",
                        "--method",
                        "post",
                        "--subscription",
                        SUBSCRIPTION,
                        "--resource",
                        "https://api.loganalytics.io",
                        "--url",
                        f"https://api.loganalytics.io/v1/workspaces/{WORKSPACE}/query",
                        "--body",
                        f"@{body_path}",
                        "-o",
                        "json",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=60,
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

        cls.results = {}
        for offset in range(0, len(hosts), 6):
            selected = hosts[offset:offset + 6]
            inventory = ", ".join(f"'{host}', '/test/{host}'" for host in selected)
            batch = [entry for host in selected for entry in rows[host]]
            fixture = (
                f"({table} [{', '.join(batch)}]"
                " | extend SyslogMessage=base64_decode_tostring(Raw))"
            )
            statement = query.replace(
                "__OS_UPDATES_EXPECTED_SERVERS_KQL__", inventory
            ).replace("let RawEvents = materialize(Syslog", f"let RawEvents = materialize({fixture}")
            cls.results.update(
                (item["Server"], item)
                for item in execute(statement)
                if item["Server"] in selected
            )

    def test_only_fresh_strictly_over_eight_day_partial_samples_alert(self):
        self.assertEqual(
            {
                host
                for host, result in self.results.items()
                if result["OverEightDaySignal"] == "True"
            },
            {"overdue"},
        )

    def test_unknown_stale_missing_and_nonpositive_samples_are_not_health(self):
        self.assertEqual(self.results["unknown"]["CurrentObservation"], "Unknown")
        self.assertEqual(
            self.results["unknown_after_positive"]["CurrentObservation"], "Unknown"
        )
        self.assertEqual(self.results["stale"]["CurrentObservation"], "Stale")
        self.assertEqual(self.results["missing"]["CurrentObservation"], "Missing")
        for host in ("zero", "unverified", "threshold_exact", "below_threshold"):
            self.assertEqual(self.results[host]["CurrentObservation"], "Partial")

    def test_replay_conflict_identity_and_invalid_payloads_cannot_raise_signal(self):
        for host in (
            "malformed_after",
            "replay",
            "conflict",
            "sequence_regression",
            "epoch_reset",
            "unorderable_epoch",
            "spoof",
            "wrongcomputer",
            "wrongsource",
            "future",
            "old_metadata",
            "invalid_oldest",
            "timestamp_skew",
            "expired_replay",
        ):
            self.assertEqual(self.results[host]["OverEightDaySignal"], "False", host)
        self.assertEqual(self.results["conflict"]["CurrentObservation"], "Unknown or conflicting")
        self.assertEqual(
            self.results["sequence_regression"]["CurrentObservation"], "Unknown or conflicting"
        )
        self.assertEqual(
            self.results["unorderable_epoch"]["CurrentObservation"],
            "Unknown or conflicting",
        )
        self.assertEqual(self.results["wrongcomputer"]["CurrentObservation"], "Unknown or conflicting")


if __name__ == "__main__":
    unittest.main()
