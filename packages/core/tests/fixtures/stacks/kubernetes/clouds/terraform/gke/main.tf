provider "google" {
  project = "store"
  region  = "us-central1"
}

resource "google_container_cluster" "store" {
  name                     = "store"
  location                 = "us-central1"
  remove_default_node_pool = true
  initial_node_count       = 1
}

resource "google_container_node_pool" "general" {
  name     = "general"
  cluster  = google_container_cluster.store.name
  location = "us-central1"

  autoscaling {
    min_node_count = 1
    max_node_count = 7
  }

  node_config {
    machine_type = "e2-standard-2"
    disk_size_gb = 50
    disk_type    = "pd-balanced"
  }
}
