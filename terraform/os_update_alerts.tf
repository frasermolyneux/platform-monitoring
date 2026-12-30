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
