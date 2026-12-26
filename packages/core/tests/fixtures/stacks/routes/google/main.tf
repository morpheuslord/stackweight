resource "google_compute_global_forwarding_rule" "https" {
  name = "fr"
  target = google_compute_target_https_proxy.p.id
  port_range = "443"
  load_balancing_scheme = "EXTERNAL_MANAGED"
}
resource "google_compute_target_https_proxy" "p" {
  name = "p"
  url_map = google_compute_url_map.m.id
}
resource "google_compute_url_map" "m" {
  name = "m"
  default_service = google_compute_backend_service.web.id
  host_rule {
    hosts = ["shop.example.com"]
    path_matcher = "shop"
  }
  path_matcher {
    name = "shop"
    default_service = google_compute_backend_service.web.id
    path_rule {
      paths = ["/api", "/api/*"]
      route_action {
        weighted_backend_services {
          backend_service = google_compute_backend_service.api.id
          weight = 95
        }
        weighted_backend_services {
          backend_service = google_compute_backend_service.run.id
          weight = 5
        }
      }
    }
  }
}
resource "google_compute_backend_service" "web" {
  name = "web"
  backend {
    group = google_compute_region_instance_group_manager.a.instance_group
    balancing_mode = "RATE"
    max_rate_per_instance = 100
    capacity_scaler = 1.0
  }
  backend {
    group = google_compute_region_instance_group_manager.b.instance_group
    balancing_mode = "RATE"
    max_rate_per_instance = 100
    capacity_scaler = 0.5
  }
}
resource "google_compute_backend_service" "api" {
  name = "api"
  backend {
    group = google_compute_region_instance_group_manager.a.instance_group
  }
}
resource "google_compute_backend_service" "run" {
  name = "run"
  backend {
    group = google_compute_region_network_endpoint_group.neg.id
  }
}
resource "google_compute_region_network_endpoint_group" "neg" {
  name = "neg"
  region = "europe-west1"
  network_endpoint_type = "SERVERLESS"
  cloud_run {
    service = google_cloud_run_v2_service.s.name
  }
}
resource "google_cloud_run_v2_service" "s" {
  name = "s"
  location = "europe-west1"
}
resource "google_compute_instance_template" "t" {
  name = "t"
  machine_type = "n2-standard-2"
}
resource "google_compute_region_instance_group_manager" "a" {
  name = "a"
  region = "europe-west1"
  target_size = 4
  version { instance_template = google_compute_instance_template.t.id }
  base_instance_name = "a"
}
resource "google_compute_region_instance_group_manager" "b" {
  name = "b"
  region = "europe-west1"
  target_size = 2
  version { instance_template = google_compute_instance_template.t.id }
  base_instance_name = "b"
}
