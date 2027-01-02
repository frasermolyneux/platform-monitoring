# Platform Monitoring

[![Build and Test](https://github.com/frasermolyneux/platform-monitoring/actions/workflows/build-and-test.yml/badge.svg)](https://github.com/frasermolyneux/platform-monitoring/actions/workflows/build-and-test.yml)
[![Code Quality](https://github.com/frasermolyneux/platform-monitoring/actions/workflows/codequality.yml/badge.svg)](https://github.com/frasermolyneux/platform-monitoring/actions/workflows/codequality.yml)
[![Dependabot Auto-Merge](https://github.com/frasermolyneux/platform-monitoring/actions/workflows/dependabot-automerge.yml/badge.svg)](https://github.com/frasermolyneux/platform-monitoring/actions/workflows/dependabot-automerge.yml)
[![Deploy Dev](https://github.com/frasermolyneux/platform-monitoring/actions/workflows/deploy-dev.yml/badge.svg)](https://github.com/frasermolyneux/platform-monitoring/actions/workflows/deploy-dev.yml)
[![Deploy Prd](https://github.com/frasermolyneux/platform-monitoring/actions/workflows/deploy-prd.yml/badge.svg)](https://github.com/frasermolyneux/platform-monitoring/actions/workflows/deploy-prd.yml)
[![Destroy Environment](https://github.com/frasermolyneux/platform-monitoring/actions/workflows/destroy-environment.yml/badge.svg)](https://github.com/frasermolyneux/platform-monitoring/actions/workflows/destroy-environment.yml)
[![PR Verify](https://github.com/frasermolyneux/platform-monitoring/actions/workflows/pr-verify.yml/badge.svg)](https://github.com/frasermolyneux/platform-monitoring/actions/workflows/pr-verify.yml)

## Documentation

- [Manual Steps](/docs/manual-steps.md) - Secrets to seed alert contact details
- [Consuming Platform Monitoring](/docs/consuming-platform-monitoring.md) - How downstream workloads read shared monitoring outputs
- [Cost Budgets](/docs/cost-budgets.md) - Subscription/workload policy, scope contract and approval-gated adoption

## Overview

This repository contains Terraform configurations that build a shared Azure Monitor stack for the platform, including central Log Analytics workspaces, reusable data collection rules, severity-based action groups (P0–P4), and a Key Vault seeded with placeholder alert contacts. Production can place an additional noncritical telemetry workspace in a separate subscription while retaining central ownership and shared outputs. Resource groups and backend settings are sourced from the platform-workloads remote state so environments stay consistent across dev and prd. A secondary Terraform root under `terraform-sub/` wires subscription-level Resource Health and Service Health alerts to the shared action groups. Outputs expose workspace, data collection rule, and action group identifiers for downstream workloads to attach telemetry and alert rules without duplicating infrastructure.

The Terraform-managed production workbooks include a bare-metal fleet health information radiator. It combines Azure Arc connection state, recent Heartbeat telemetry, Ansible pull status and errors, backup results, unresolved alerts, and historical Resource Health signals. Configuration reconciliation is marked failed, stale, or missing when the structured server telemetry does not demonstrate a recent successful pull. Alert rows open the Azure Monitor alert details blade so operators can inspect, acknowledge, or close incidents after confirming that current health evidence is green. Viewers require read access to both the platform-management subscription and the subscription containing the noncritical Log Analytics workspace. Servers expected to publish backup-health telemetry are declared through `backup_expected_servers`; this keeps missing telemetry in an alerting state instead of treating silence as recovery.

The fleet workbook also shows provisional v0 OS-update observations for the Arc
resources in `os_updates_expected_servers`. These unverified reports do not prove
observer or update health, security priority, backlog age, or run success.
The production missing-observation alert reports an expected host with no valid
v0 observation for three hours; host and transport health remain unknown, so
check Arc heartbeat. Three hours and five minutes of permitted future clock skew
are provisional engineering defaults. A later valid observation resolves the
alert; replaying an old observation cannot. A separate per-host alert reports
when the latest valid cached APT scan observation is `failed`; it does not report
patch-run failure. A later `cached` scan clears that condition, but `cached`
does not prove fresh metadata, successful updates, or security. If observations
stop, the scan-failure alert also resolves after its 48-hour lookback expires:
that is not evidence of recovery. Check the missing-observation alert and a newer
valid scan before treating the failure as recovered. Conflicting scan outcomes
with the same observation timestamp remain failed until a later observation.
The Arc source ID and payload identity checks identify the reporting resource;
they do not authenticate the local process. Log Analytics delays and alert
evaluation failures can delay or prevent notification.

The per-host and mode reported-run-failure alert is a partial signal from
`platform-os-updates-run-v0` callbacks, not complete update-failure coverage.
It distinguishes `install`, `download_only`, and `unknown` and does not infer
remediation from a success or silence. The five-minute evaluation, 15-minute
ingestion window, and 24-hour callback-age cap are provisional engineering
defaults. Failures for the same host and mode coalesce while the alert is fired;
late data, evaluation failures, and the age cap can cause misses, and replays
can fire again. Automatic resolution means the report window expired, not that
the failure was fixed. Failure notification delivery remains unverified until
observed for a real failure.

The security-origin sample has a per-host stream alert and a separate alert for
a partial sample reporting a package pending for at least 26 hours. Its
cached-source coverage is partial, severity
is unknown, and the sampled age does not establish an update attempt, continuous
presence or the same fix. ESM `not_visible` is unassessed; `visible` is not
complete coverage. The workbook shows the newest observation, stream freshness
and whether a prior positive expired or a scoped zero was observed.

The sampled safe-upgrade resolver signal also has a per-host alert when its
oldest tracked package identity is observed pending for more than eight days.
This is a partial cached-APT diagnostic, not full backlog, security, installability
or update-attempt coverage. The producer resets age after a gap over 30 hours,
state or identity loss, or stale metadata; alert resolution and missing,
unknown, null or zero samples are not remediation or a healthy result.

The security-origin age alert coalesces by host and retains the most recent
positive through unknown observations only while that positive is less than
three hours old.
This avoids re-firing old evidence after activation; a longer hold would
require durable alert state. A newer valid zero with the same epoch and ESM
visibility means only one sample found no pending packages. The alert can also
resolve on expiry, missing or invalid observations, or a reset; closure is
never proof of remediation. An unorderable other-epoch record does not by itself
end the three-hour hold, but may conceal a real reset. The stream alert
distinguishes `Missing` (no valid
security event for three hours) from `ReportedUnknown` (valid unknown samples
spanning at least three hours, with no observed valid partial between them and
no sample gap over three hours). This is sampled evidence, not proof of
continuous unknown status; lost or delayed events and clock skew can change or
delay the result. A partial sample with a null aged count ends the observed
unknown run, not the age-collection period. Invalid or missing samples do not
prove recovery. An unorderable record from another epoch does not by itself
reset the valid unknown run, but may conceal a real epoch change; the signal
reports only valid samples, not current state or uninterrupted failure.
Stateful alert closure, including on a later partial, expiry or missing data, is
not remediation. Conflicting replays make their epoch unknown until the
conflict leaves the 48-hour lookback or a new epoch is observed;
fresh observations in that epoch do not clear the freshness alert. Source
timestamps, delivery gaps and the 48-hour query limit can hide findings; Arc
identity does not authenticate the local process.

The workbook's KQL fixture tests use a read-only Log Analytics query with inline
data, without emitting events. Set `OS_UPDATES_TEST_WORKSPACE_ID` and
`OS_UPDATES_TEST_SUBSCRIPTION_ID` before running
`python -m unittest scripts.test_os_update_observations scripts.test_os_update_alerts scripts.test_os_update_security scripts.test_os_update_sampled_safe_age`.

The shared stack also alerts on Linux root filesystems below the warning or
critical free-space thresholds and on structured managed-database health events
that report connection or binary-log pressure.

## Pull request plans

On non-draft pull requests, opening, pushing a new head, reopening or marking
ready for review runs the Dev plan. Two labels change this behavior:

| Label | When added and on subsequent source events while present |
| --- | --- |
| `deploy-dev` | Plan **and apply** Dev core and subscriptions instead of the plan-only job. |
| `run-prd-plan` | Also plan Production core and subscriptions on same-repository PRs only, using the Production environment. Never applies Production. |

Deploy Dev handles label additions separately from PR Verify's source checks.
Other label additions may show skipped workflows but do not repeat plans or
deployments. Removing a label does not start or cancel work. Check the current
head's source run, not a label run, for `terraform-plan-dev`. This check requires
a successful Dev preview or, with `deploy-dev`, successful core and subscription
applies. Missing, failed, cancelled or skipped work on the selected path cannot pass.

## Contributing

Please read the [contributing](CONTRIBUTING.md) guidance; this is a learning and development project.

## Security

Please read the [security](SECURITY.md) guidance; I am always open to security feedback through email or opening an issue.
