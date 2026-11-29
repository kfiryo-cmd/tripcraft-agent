variable "project_id" {
  description = "Target Google Cloud project ID for deploying TripCraft."
  type        = string
}

variable "region" {
  description = "Primary Google Cloud region (e.g., us-central1)."
  type        = string
  default     = "us-central1"
}

variable "service_name" {
  description = "Cloud Run service and resource name prefix."
  type        = string
  default     = "tripcraft-agent"
}

variable "container_image" {
  description = "Artifact Registry container image URI built from the root Dockerfile."
  type        = string
  default     = "us-central1-docker.pkg.dev/example-project/tripcraft-repo/tripcraft-agent:latest"
}

variable "fast_model" {
  description = "Gemini model ID for fast triage, parallel research, formatting, and compaction."
  type        = string
  default     = "gemini-2.5-flash"
}

variable "reasoning_model" {
  description = "Gemini model ID for multi-city itinerary planning and constraint optimization."
  type        = string
  default     = "gemini-2.5-pro"
}

variable "hitl_hotel_deposit_threshold_usd" {
  description = "USD deposit threshold above which hotel bookings pause for HITL confirmation."
  type        = number
  default     = 200
}

variable "model_armor_prompt_template" {
  description = "Optional full resource name of a Google Cloud Model Armor prompt template."
  type        = string
  default     = ""
}

variable "model_armor_response_template" {
  description = "Optional full resource name of a Google Cloud Model Armor response template."
  type        = string
  default     = ""
}
