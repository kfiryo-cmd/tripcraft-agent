# Secret Manager containers only — secret payloads are added out-of-band via
# `gcloud secrets versions add` so no sensitive values ever enter Terraform state or Git.

resource "google_secret_manager_secret" "google_api_key" {
  project   = var.project_id
  secret_id = "tripcraft-google-api-key"

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled_apis]
}

resource "google_secret_manager_secret" "session_db_url" {
  project   = var.project_id
  secret_id = "tripcraft-session-db-url"

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled_apis]
}
