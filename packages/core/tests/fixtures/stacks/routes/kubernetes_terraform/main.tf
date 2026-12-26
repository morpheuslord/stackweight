resource "kubernetes_deployment_v1" "web" {
  metadata { 
    name = "web"
    namespace = "shop"
  }
  spec {
    replicas = 3
    selector { match_labels = { app = "web" } }
    template {
      metadata { labels = { app = "web" } }
      spec { 
        container {
          name = "web"
          image = "web"
        }
      }
    }
  }
}
resource "kubernetes_deployment_v1" "next" {
  metadata { 
    name = "next"
    namespace = "shop"
  }
  spec {
    replicas = 1
    selector { match_labels = { app = "next" } }
    template {
      metadata { labels = { app = "next" } }
      spec { 
        container {
          name = "web"
          image = "web"
        }
      }
    }
  }
}
resource "kubernetes_service_v1" "web" {
  metadata { 
    name = "web"
    namespace = "shop"
  }
  spec {
    selector = { app = "web" }
    port { port = 80 }
  }
}
resource "kubernetes_service_v1" "next" {
  metadata { 
    name = "next"
    namespace = "shop"
  }
  spec {
    selector = { app = kubernetes_deployment_v1.next.spec[0].template[0].metadata[0].labels.app }
    port { port = 80 }
  }
}
resource "kubernetes_ingress_v1" "web" {
  metadata { 
    name = "web"
    namespace = "shop"
  }
  spec {
    ingress_class_name = "nginx"
    rule {
      host = "shop.example.com"
      http {
        path {
          path = "/"
          path_type = "Prefix"
          backend { 
            service { 
              name = kubernetes_service_v1.web.metadata[0].name
              port { number = 80 }
            }
          }
        }
        path {
          path = "/next"
          path_type = "Prefix"
          backend { 
            service { 
              name = "next"
              port { number = 80 }
            }
          }
        }
      }
    }
  }
}
resource "kubernetes_manifest" "route" {
  manifest = {
    apiVersion = "gateway.networking.k8s.io/v1"
    kind = "HTTPRoute"
    metadata = { name = "r", namespace = "shop" }
    spec = {
      parentRefs = [{ name = "gw" }]
      hostnames = ["gw.example.com"]
      rules = [{ backendRefs = [{ name = "web", port = 80, weight = 3 }, { name = "next", port = 80, weight = 1 }] }]
    }
  }
}
resource "kubernetes_manifest" "gw" {
  manifest = {
    apiVersion = "gateway.networking.k8s.io/v1"
    kind = "Gateway"
    metadata = { name = "gw", namespace = "shop" }
    spec = { gatewayClassName = "x", listeners = [{ name = "http", port = 80, protocol = "HTTP" }] }
  }
}
