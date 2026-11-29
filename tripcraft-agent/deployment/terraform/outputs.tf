output "cloud_run_service_url" {
  description = "HTTPS endpoint for the deployed TripCraft Cloud Run service."
  value       = google_cloud_run_v2_service.tripcraft_service.uri
}

output "runtime_service_account_email" {
  description = "Least-privilege Service Account running TripCraft."
  value       = google_service_account.agent_runtime.email
}

output "artifact_registry_repository" {
  description = "Artifact Registry repository ID for container images."
  value       = google_artifact_registry_repository.docker_repo.id
}

output "staging_bucket_url" {
  description = "GCS staging bucket URI for Vertex AI Agent Engine deployments."
  value       = google_storage_bucket.staging_and_artifacts.url
}

output "dlp_inspect_template_name" {
  description = "Resource name of the Cloud DLP PII inspection template."
  value       = google_data_loss_prevention_inspect_template.travel_pii_template.name
}

output "session_db_connection_name" {
  description = "Cloud SQL connection name for persistent ADK DatabaseSessionService."
  value       = google_sql_database_instance.sessions_postgres.connection_name
}
