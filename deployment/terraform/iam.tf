resource "google_service_account" "agent_runtime" {
  account_id   = "${var.service_name}-sa"
  display_name = "TripCraft ADK Agent Runtime Service Account"
  description  = "Least-privilege runtime identity for TripCraft Cloud Run / Agent Engine."
  project      = var.project_id
}

locals {
  runtime_roles = toset([
    "roles/aiplatform.user",
    "roles/cloudsql.client",
    "roles/cloudtrace.agent",
    "roles/dlp.user",
    "roles/logging.logWriter",
    "roles/secretmanager.secretAccessor",
    "roles/storage.objectUser",
  ])
}

resource "google_project_iam_member" "agent_runtime_roles" {
  for_each = local.runtime_roles

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.agent_runtime.email}"
}
