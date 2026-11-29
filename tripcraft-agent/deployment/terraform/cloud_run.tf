resource "google_cloud_run_v2_service" "tripcraft_service" {
  project  = var.project_id
  name     = var.service_name
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"

  template {
    service_account = google_service_account.agent_runtime.email

    scaling {
      min_instance_count = 0
      max_instance_count = 5
    }

    volumes {
      name = "cloudsql"
      cloud_sql_instance {
        instances = [google_sql_database_instance.sessions_postgres.connection_name]
      }
    }

    containers {
      image = var.container_image

      ports {
        container_port = 8080
      }

      volume_mounts {
        name       = "cloudsql"
        mount_path = "/cloudsql"
      }

      env {
        name  = "TRIPCRAFT_ENV"
        value = "gcp"
      }
      env {
        name  = "GOOGLE_GENAI_USE_VERTEXAI"
        value = "TRUE"
      }
      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = var.region
      }
      env {
        name  = "TRIPCRAFT_FAST_MODEL"
        value = var.fast_model
      }
      env {
        name  = "TRIPCRAFT_REASONING_MODEL"
        value = var.reasoning_model
      }
      env {
        name  = "USE_SECRET_MANAGER"
        value = "true"
      }
      env {
        name  = "OTEL_EXPORTER_MODE"
        value = "cloud_trace"
      }
      env {
        name  = "ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS"
        value = "false"
      }
      env {
        name  = "ENABLE_CLOUD_DLP"
        value = "true"
      }
      env {
        name  = "HITL_HOTEL_DEPOSIT_THRESHOLD_USD"
        value = tostring(var.hitl_hotel_deposit_threshold_usd)
      }
      env {
        name  = "MODEL_ARMOR_PROMPT_TEMPLATE"
        value = var.model_armor_prompt_template
      }
      env {
        name  = "MODEL_ARMOR_RESPONSE_TEMPLATE"
        value = var.model_armor_response_template
      }
      env {
        name = "SESSION_DB_URL"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.session_db_url.secret_id
            version = "latest"
          }
        }
      }

      resources {
        limits = {
          cpu    = "2"
          memory = "2Gi"
        }
      }
    }
  }

  depends_on = [
    google_project_service.enabled_apis,
    google_project_iam_member.agent_runtime_roles,
    google_secret_manager_secret.session_db_url,
    google_sql_database.sessions_db,
  ]
}
