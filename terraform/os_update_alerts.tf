locals {
  os_updates_security_query = replace(
    file("${path.module}/queries/os_update_security.kql"),
    "__OS_UPDATES_EXPECTED_SERVERS_KQL__",
    local.os_updates_expected_servers_kql
  )

  os_updates_sampled_safe_age_query = replace(
    file("${path.module}/queries/os_update_sampled_safe_age.kql"),
    "__OS_UPDATES_EXPECTED_SERVERS_KQL__",
    local.os_updates_expected_servers_kql
  )
}

resource "azurerm_monitor_scheduled_query_rules_alert_v2" "os_update_observation_missing" {
  count    = var.noncritical_log_analytics.enabled && length(var.os_updates_expected_servers) > 0 ? 1 : 0
  provider = azurerm.noncritical

  name                = "platform-os-update-observation-missing-${var.environment}"
  resource_group_name = azurerm_resource_group.noncritical_monitoring[0].name
  location            = azurerm_resource_group.noncritical_monitoring[0].location

  evaluation_frequency      = "PT5M"
  window_duration           = "PT5M"
  query_time_range_override = "PT4H"
  scopes                    = [azurerm_log_analytics_workspace.noncritical[0].id]
  severity                  = 2
  description               = "No valid OS update observation for 3 hours. Host and transport status are unknown; check Arc heartbeat. This is not an update or scan failure alert."
  enabled                   = true
  auto_mitigation_enabled   = true

  criteria {
    query = <<-KQL
      let ExpectedServers = datatable(Server:string, SourceId:string) [${local.os_updates_expected_servers_kql}];
      let ValidObservations = Syslog
          | where TimeGenerated >= ago(4h)
          | where Facility == "local0" and ProcessName == "platform-os-updates"
          | extend SourceId=tolower(_ResourceId), Event=parse_json(SyslogMessage)
          | join kind=inner ExpectedServers on SourceId
          | extend ObservedAt=todatetime(Event.observed_at), ScanStarted=todatetime(Event.scan.started_at)
          | where gettype(Event) == "dictionary" and gettype(Event.scan) == "dictionary"
          | where tostring(Event.schema) == "platform-os-updates-observation-v0"
          | where tolower(Computer) == Server and tolower(tostring(Event.host)) == Server
          | where isnotnull(ObservedAt) and isnotnull(ScanStarted)
          | where ObservedAt <= now() + 5m and ObservedAt <= TimeGenerated + 5m
          | where ScanStarted <= ObservedAt and ScanStarted <= now() + 5m
          | where tostring(Event.scan.outcome) in ("cached", "failed")
          | where tostring(Event.scan.id) matches regex "^[0-9a-f]{32}$"
          | where tostring(Event.epoch) matches regex "^[0-9a-f]{32}$"
          | where gettype(Event.sequence) == "long" and tolong(Event.sequence) >= 1
          | summarize LastObserved=max(ObservedAt) by Server;
      ExpectedServers
      | join kind=leftouter ValidObservations on Server
      | where isnull(LastObserved) or LastObserved <= ago(3h)
      | project TimeGenerated=now(), Server
    KQL

    dimension {
      name     = "Server"
      operator = "Include"
      values   = ["*"]
    }

    time_aggregation_method = "Count"
    threshold               = 0
    operator                = "GreaterThan"

    failing_periods {
      minimum_failing_periods_to_trigger_alert = 1
      number_of_evaluation_periods             = 1
    }
  }

  action {
    action_groups = [azurerm_monitor_action_group.moderate.id]
  }

  tags = merge(var.tags, {
    TelemetryClass = "Noncritical"
  })
}

resource "azurerm_monitor_scheduled_query_rules_alert_v2" "os_update_cached_scan_failure" {
  count    = var.noncritical_log_analytics.enabled && length(var.os_updates_expected_servers) > 0 ? 1 : 0
  provider = azurerm.noncritical

  name                = "platform-os-update-cached-scan-failure-${var.environment}"
  resource_group_name = azurerm_resource_group.noncritical_monitoring[0].name
  location            = azurerm_resource_group.noncritical_monitoring[0].location

  evaluation_frequency      = "PT5M"
  window_duration           = "PT5M"
  query_time_range_override = "P2D"
  scopes                    = [azurerm_log_analytics_workspace.noncritical[0].id]
  severity                  = 2
  description               = "The latest valid cached APT scan observation reports failure, not a patch-run failure. Alert resolution after 48 hours without an observation does not prove recovery; check the missing-observation alert."
  enabled                   = true
  auto_mitigation_enabled   = true

  criteria {
    query = <<-KQL
      let ExpectedServers = datatable(Server:string, SourceId:string) [${local.os_updates_expected_servers_kql}];
      let ValidObservations = materialize(Syslog
          | where TimeGenerated >= ago(48h)
          | where Facility == "local0" and ProcessName == "platform-os-updates"
          | extend SourceId=tolower(_ResourceId), Event=parse_json(SyslogMessage)
          | join kind=inner ExpectedServers on SourceId
          | extend ObservedAt=todatetime(Event.observed_at), ScanStarted=todatetime(Event.scan.started_at)
          | where gettype(Event) == "dictionary" and gettype(Event.scan) == "dictionary"
          | where tostring(Event.schema) == "platform-os-updates-observation-v0"
          | where tolower(Computer) == Server and tolower(tostring(Event.host)) == Server
          | where isnotnull(ObservedAt) and isnotnull(ScanStarted)
          | where ObservedAt >= ago(48h) and ObservedAt <= now() + 5m and ObservedAt <= TimeGenerated + 5m
          | where ScanStarted <= ObservedAt and ScanStarted <= now() + 5m
          | where tostring(Event.scan.outcome) in ("cached", "failed")
          | where tostring(Event.scan.id) matches regex "^[0-9a-f]{32}$"
          | where tostring(Event.epoch) matches regex "^[0-9a-f]{32}$"
          | where gettype(Event.sequence) == "long" and tolong(Event.sequence) >= 1
          | project Server, ObservedAt, Outcome=tostring(Event.scan.outcome));
      let LatestTimes = ValidObservations | summarize LastObserved=max(ObservedAt) by Server;
      ValidObservations
      | join kind=inner LatestTimes on Server
      | where ObservedAt == LastObserved and Outcome == "failed"
      | summarize by Server
      | project TimeGenerated=now(), Server
    KQL

    dimension {
      name     = "Server"
      operator = "Include"
      values   = ["*"]
    }

    time_aggregation_method = "Count"
    threshold               = 0
    operator                = "GreaterThan"

    failing_periods {
      minimum_failing_periods_to_trigger_alert = 1
      number_of_evaluation_periods             = 1
    }
  }

  action {
    action_groups = [azurerm_monitor_action_group.moderate.id]
  }

  tags = merge(var.tags, {
    TelemetryClass = "Noncritical"
  })
}

resource "azurerm_monitor_scheduled_query_rules_alert_v2" "os_update_reported_run_failure" {
  count    = var.noncritical_log_analytics.enabled && length(var.os_updates_expected_servers) > 0 ? 1 : 0
  provider = azurerm.noncritical

  name                = "platform-os-update-reported-run-failure-${var.environment}"
  resource_group_name = azurerm_resource_group.noncritical_monitoring[0].name
  location            = azurerm_resource_group.noncritical_monitoring[0].location

  evaluation_frequency      = "PT5M"
  window_duration           = "PT5M"
  query_time_range_override = "P2D"
  scopes                    = [azurerm_log_analytics_workspace.noncritical[0].id]
  severity                  = 2
  description               = "An unattended-upgrades callback reported failure; check the mode. Resolution means the report window expired, not that the failure was remediated. Repeated failures can be coalesced."
  enabled                   = true
  auto_mitigation_enabled   = true

  criteria {
    query = <<-KQL
      let ExpectedServers = datatable(Server:string, SourceId:string) [${local.os_updates_expected_servers_kql}];
      Syslog
      | where TimeGenerated >= ago(48h)
      | where Facility == "local0" and ProcessName == "platform-os-updates-run"
      | extend IngestedAt=ingestion_time(), SourceId=tolower(_ResourceId), Event=parse_json(SyslogMessage)
      | where IngestedAt > ago(15m) and IngestedAt <= now()
      | join kind=inner ExpectedServers on SourceId
      | extend CallbackAt=todatetime(Event.callback_at), Mode=tostring(Event.mode)
      | where gettype(Event) == "dictionary" and tostring(Event.schema) == "platform-os-updates-run-v0"
      | where tolower(Computer) == Server and tolower(tostring(Event.host)) == Server
      | where gettype(Event.success) == "bool" and tobool(Event.success) == false
      | where gettype(Event.event_id) in ("string", "guid") and tostring(Event.event_id) matches regex "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
      | where isnotnull(CallbackAt) and CallbackAt > ago(24h) and CallbackAt <= now() + 5m and CallbackAt <= TimeGenerated + 5m
      | where Mode in ("install", "download_only", "unknown")
      | where isnull(Event.invocation_id) or (gettype(Event.invocation_id) == "string" and tostring(Event.invocation_id) matches regex "^[0-9a-f]{32}$" and tostring(Event.invocation_id) != "00000000000000000000000000000000")
      | where isnull(Event.unit) or (gettype(Event.unit) == "string" and tostring(Event.unit) in ("apt-daily-upgrade.service", "platform-weekly-updates.service"))
      | summarize by Server, Mode
      | project TimeGenerated=now(), Server, Mode
    KQL

    dimension {
      name     = "Server"
      operator = "Include"
      values   = ["*"]
    }

    dimension {
      name     = "Mode"
      operator = "Include"
      values   = ["*"]
    }

    time_aggregation_method = "Count"
    threshold               = 0
    operator                = "GreaterThan"

    failing_periods {
      minimum_failing_periods_to_trigger_alert = 1
      number_of_evaluation_periods             = 1
    }
  }

  action {
    action_groups = [azurerm_monitor_action_group.moderate.id]
  }

  tags = merge(var.tags, {
    TelemetryClass = "Noncritical"
  })
}

resource "azurerm_monitor_scheduled_query_rules_alert_v2" "os_update_security_observation_missing" {
  count    = var.noncritical_log_analytics.enabled && length(var.os_updates_expected_servers) > 0 ? 1 : 0
  provider = azurerm.noncritical

  name                = "platform-os-update-security-observation-missing-${var.environment}"
  resource_group_name = azurerm_resource_group.noncritical_monitoring[0].name
  location            = azurerm_resource_group.noncritical_monitoring[0].location

  evaluation_frequency      = "PT5M"
  window_duration           = "PT5M"
  query_time_range_override = "P2D"
  scopes                    = [azurerm_log_analytics_workspace.noncritical[0].id]
  severity                  = 2
  description               = "Security-stream observations are missing or sampled unknown for at least three hours. Coverage and host status are unknown; closure does not prove remediation."
  enabled                   = true
  auto_mitigation_enabled   = true

  criteria {
    query = "${local.os_updates_security_query}\n| extend AlertCondition=case(not(StreamFresh), \"Missing\", PersistentUnknown, \"ReportedUnknown\", \"\")\n| where isnotempty(AlertCondition)\n| project TimeGenerated, Server, AlertCondition"

    dimension {
      name     = "Server"
      operator = "Include"
      values   = ["*"]
    }

    dimension {
      name     = "AlertCondition"
      operator = "Include"
      values   = ["*"]
    }

    time_aggregation_method = "Count"
    threshold               = 0
    operator                = "GreaterThan"

    failing_periods {
      minimum_failing_periods_to_trigger_alert = 1
      number_of_evaluation_periods             = 1
    }
  }

  action {
    action_groups = [azurerm_monitor_action_group.moderate.id]
  }

  tags = merge(var.tags, {
    TelemetryClass = "Noncritical"
  })
}

resource "azurerm_monitor_scheduled_query_rules_alert_v2" "os_update_security_aged" {
  count    = var.noncritical_log_analytics.enabled && length(var.os_updates_expected_servers) > 0 ? 1 : 0
  provider = azurerm.noncritical

  name                = "platform-os-update-security-aged-${var.environment}"
  resource_group_name = azurerm_resource_group.noncritical_monitoring[0].name
  location            = azurerm_resource_group.noncritical_monitoring[0].location

  evaluation_frequency      = "PT5M"
  window_duration           = "PT5M"
  query_time_range_override = "P2D"
  scopes                    = [azurerm_log_analytics_workspace.noncritical[0].id]
  severity                  = 2
  description               = "Partial sampled security-origin package age is at least 26 hours; severity is unknown. Alert closure does not prove remediation or complete coverage."
  enabled                   = true
  auto_mitigation_enabled   = true

  criteria {
    query = "${local.os_updates_security_query}\n| where AgeSignal\n| project TimeGenerated, Server"

    dimension {
      name     = "Server"
      operator = "Include"
      values   = ["*"]
    }

    time_aggregation_method = "Count"
    threshold               = 0
    operator                = "GreaterThan"

    failing_periods {
      minimum_failing_periods_to_trigger_alert = 1
      number_of_evaluation_periods             = 1
    }
  }

  action {
    action_groups = [azurerm_monitor_action_group.moderate.id]
  }

  tags = merge(var.tags, {
    TelemetryClass = "Noncritical"
  })
}

resource "azurerm_monitor_scheduled_query_rules_alert_v2" "os_update_sampled_safe_upgrade_aged" {
  count    = var.noncritical_log_analytics.enabled && length(var.os_updates_expected_servers) > 0 ? 1 : 0
  provider = azurerm.noncritical

  name                = "platform-os-update-sampled-safe-upgrade-aged-${var.environment}"
  resource_group_name = azurerm_resource_group.noncritical_monitoring[0].name
  location            = azurerm_resource_group.noncritical_monitoring[0].location

  evaluation_frequency      = "PT5M"
  window_duration           = "PT5M"
  query_time_range_override = "P2D"
  scopes                    = [azurerm_log_analytics_workspace.noncritical[0].id]
  severity                  = 2
  description               = "Partial diagnostic: the newest fresh sampled APT safe-upgrade resolver observation has an oldest tracked package identity over 8 days old. It does not prove continuous availability, installability, a security fix or an update attempt. Missing, stale, unknown or non-positive samples and alert closure do not prove remediation or complete coverage."
  enabled                   = true
  auto_mitigation_enabled   = true

  criteria {
    query = "${local.os_updates_sampled_safe_age_query}\n| where OverEightDaySignal\n| project TimeGenerated, Server"

    dimension {
      name     = "Server"
      operator = "Include"
      values   = ["*"]
    }

    time_aggregation_method = "Count"
    threshold               = 0
    operator                = "GreaterThan"

    failing_periods {
      minimum_failing_periods_to_trigger_alert = 1
      number_of_evaluation_periods             = 1
    }
  }

  action {
    action_groups = [azurerm_monitor_action_group.moderate.id]
  }

  tags = merge(var.tags, {
    TelemetryClass = "Noncritical"
  })
}
