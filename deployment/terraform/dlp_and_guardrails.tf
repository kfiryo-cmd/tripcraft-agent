resource "google_data_loss_prevention_inspect_template" "travel_pii_template" {
  parent       = "projects/${var.project_id}/locations/global"
  display_name = "TripCraft Travel PII Redaction Template"
  description  = "Inspects traveler prompts, logs, and memory payloads for sensitive PII."

  inspect_config {
    min_likelihood = "POSSIBLE"
    include_quote  = false

    info_types {
      name = "EMAIL_ADDRESS"
    }
    info_types {
      name = "PHONE_NUMBER"
    }
    info_types {
      name = "CREDIT_CARD_NUMBER"
    }
    info_types {
      name = "PASSPORT"
    }
    info_types {
      name = "US_SOCIAL_SECURITY_NUMBER"
    }
    info_types {
      name = "DATE_OF_BIRTH"
    }
  }

  depends_on = [google_project_service.enabled_apis]
}
