environment   = "prd"
workload_name = "platform-monitoring"
location      = "uksouth"

subscription_id = "7760848c-794d-4a19-8cb2-52f71a21ac2b"

noncritical_log_analytics = {
  enabled                         = true
  subscription_id                 = "6cad03c1-9e98-4160-8ebe-64dd30f1bbc7"
  resource_group_name             = "rg-platform-monitoring-noncritical-prd-uksouth"
  workspace_name                  = "log-platform-monitoring-noncritical-prd-uksouth"
  linux_data_collection_rule_name = "dcr-platform-monitoring-linux-noncritical-prd-uksouth"
}

backup_expected_servers = [
  "ns346663",
  "ns5019527",
]

os_updates_expected_servers = {
  ns346663  = "/subscriptions/7760848c-794d-4a19-8cb2-52f71a21ac2b/resourcegroups/rg-platform-baremetal-prd-uksouth/providers/microsoft.hybridcompute/machines/ns346663"
  ns5019527 = "/subscriptions/7760848c-794d-4a19-8cb2-52f71a21ac2b/resourcegroups/rg-platform-baremetal-prd-uksouth/providers/microsoft.hybridcompute/machines/ns5019527"
  ns512615  = "/subscriptions/7760848c-794d-4a19-8cb2-52f71a21ac2b/resourcegroups/rg-platform-baremetal-prd-uksouth/providers/microsoft.hybridcompute/machines/ns512615"
}

tags = {
  Environment = "prd",
  Workload    = "platform-monitoring",
  DeployedBy  = "GitHub-Terraform",
  Git         = "https://github.com/frasermolyneux/platform-monitoring"
}

platform_workloads_state = {
  resource_group_name  = "rg-tf-platform-workloads-prd-uksouth-01"
  storage_account_name = "sadz9ita659lj9xb3"
  container_name       = "tfstate"
  key                  = "terraform.tfstate"
  subscription_id      = "7760848c-794d-4a19-8cb2-52f71a21ac2b"
  tenant_id            = "e56a6947-bb9a-4a6e-846a-1f118d1c3a14"
}
