resource "google_artifact_registry_repository" "docker_repo" {
  project       = var.project_id
  location      = var.region
  repository_id = "${var.service_name}-repo"
  description   = "Container registry for TripCraft ADK agent images."
  format        = "DOCKER"

  depends_on = [google_project_service.enabled_apis]
}

resource "google_storage_bucket" "staging_and_artifacts" {
  project                     = var.project_id
  name                        = "${var.project_id}-${var.service_name}-staging"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false

  versioning {
    enabled = true
  }

  depends_on = [google_project_service.enabled_apis]
}

resource "google_sql_database_instance" "sessions_postgres" {
  project             = var.project_id
  name                = "${var.service_name}-sessions-pg"
  database_version    = "POSTGRES_16"
  region              = var.region
  deletion_protection = false

  settings {
    tier = "db-f1-micro"

    backup_configuration {
      enabled = true
    }
  }

  depends_on = [google_project_service.enabled_apis]
}

resource "google_sql_database" "sessions_db" {
  project  = var.project_id
  name     = "tripcraft_sessions"
  instance = google_sql_database_instance.sessions_postgres.name
}
