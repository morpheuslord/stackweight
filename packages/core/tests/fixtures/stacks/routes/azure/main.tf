resource "azurerm_resource_group" "rg" {
  name = "rg"
  location = "westeurope"
}
resource "azurerm_linux_web_app" "blue" {
  name = "blue"
  resource_group_name = azurerm_resource_group.rg.name
  location = "westeurope"
  service_plan_id = azurerm_service_plan.p.id
}
resource "azurerm_linux_web_app" "green" {
  name = "green"
  resource_group_name = azurerm_resource_group.rg.name
  location = "northeurope"
  service_plan_id = azurerm_service_plan.p.id
}
resource "azurerm_service_plan" "p" {
  name = "p"
  os_type = "Linux"
  sku_name = "P1v3"
  location = "westeurope"
  resource_group_name = azurerm_resource_group.rg.name
}
resource "azurerm_cdn_frontdoor_profile" "fd" {
  name = "fd"
  resource_group_name = azurerm_resource_group.rg.name
  sku_name = "Standard_AzureFrontDoor"
}
resource "azurerm_cdn_frontdoor_endpoint" "ep" {
  name = "ep"
  cdn_frontdoor_profile_id = azurerm_cdn_frontdoor_profile.fd.id
}
resource "azurerm_cdn_frontdoor_origin_group" "og" {
  name = "og"
  cdn_frontdoor_profile_id = azurerm_cdn_frontdoor_profile.fd.id
}
resource "azurerm_cdn_frontdoor_origin" "blue" {
  name = "blue"
  cdn_frontdoor_origin_group_id = azurerm_cdn_frontdoor_origin_group.og.id
  host_name = azurerm_linux_web_app.blue.default_hostname
  weight = 900
  priority = 1
}
resource "azurerm_cdn_frontdoor_origin" "green" {
  name = "green"
  cdn_frontdoor_origin_group_id = azurerm_cdn_frontdoor_origin_group.og.id
  host_name = azurerm_linux_web_app.green.default_hostname
  weight = 100
  priority = 1
}
resource "azurerm_cdn_frontdoor_route" "r" {
  name = "r"
  cdn_frontdoor_endpoint_id = azurerm_cdn_frontdoor_endpoint.ep.id
  cdn_frontdoor_origin_group_id = azurerm_cdn_frontdoor_origin_group.og.id
  cdn_frontdoor_origin_ids = [azurerm_cdn_frontdoor_origin.blue.id]
  patterns_to_match = ["/*"]
  supported_protocols = ["Https"]
}
resource "azurerm_traffic_manager_profile" "tm" {
  name = "tm"
  resource_group_name = azurerm_resource_group.rg.name
  traffic_routing_method = "Priority"
  dns_config {
    relative_name = "shop"
    ttl = 30
  }
}
resource "azurerm_traffic_manager_azure_endpoint" "a" {
  name = "a"
  profile_id = azurerm_traffic_manager_profile.tm.id
  target_resource_id = azurerm_linux_web_app.blue.id
  priority = 1
}
resource "azurerm_traffic_manager_azure_endpoint" "b" {
  name = "b"
  profile_id = azurerm_traffic_manager_profile.tm.id
  target_resource_id = azurerm_linux_web_app.green.id
  priority = 2
}
resource "azurerm_public_ip" "agw" {
  name = "agw"
  allocation_method = "Static"
  location = "westeurope"
  resource_group_name = "rg"
}
resource "azurerm_application_gateway" "gw" {
  name = "gw"
  location = "westeurope"
  resource_group_name = "rg"
  sku {
    name = "Standard_v2"
    tier = "Standard_v2"
    capacity = 2
  }
  frontend_port {
    name = "p443"
    port = 443
  }
  frontend_ip_configuration {
    name = "f"
    public_ip_address_id = azurerm_public_ip.agw.id
  }
  backend_address_pool {
    name = "vms"
  }
  backend_address_pool {
    name = "app"
    fqdns = [azurerm_linux_web_app.green.default_hostname]
  }
  http_listener {
    name = "l"
    frontend_port_name = "p443"
    frontend_ip_configuration_name = "f"
    protocol = "Https"
    host_name = "gw.example.com"
  }
  request_routing_rule {
    name = "main"
    priority = 10
    rule_type = "PathBasedRouting"
    http_listener_name = "l"
    url_path_map_name = "m"
  }
  url_path_map {
    name = "m"
    default_backend_address_pool_name = "vms"
    default_backend_http_settings_name = "x"
    path_rule {
      name = "api"
      paths = ["/API/*"]
      backend_address_pool_name = "app"
      backend_http_settings_name = "x"
    }
  }
}
resource "azurerm_linux_virtual_machine_scale_set" "vmss" {
  name = "v"
  sku = "Standard_D2s_v5"
  instances = 3
  location = "westeurope"
  resource_group_name = "rg"
  network_interface {
    name = "n"
    primary = true
    ip_configuration {
      name = "i"
      primary = true
      application_gateway_backend_address_pool_ids = [for p in azurerm_application_gateway.gw.backend_address_pool : p.id if p.name == "vms"]
      load_balancer_backend_address_pool_ids = [azurerm_lb_backend_address_pool.bp.id]
    }
  }
}
resource "azurerm_lb" "lb" {
  name = "lb"
  sku = "Standard"
  location = "westeurope"
  resource_group_name = "rg"
  frontend_ip_configuration {
    name = "pub"
    subnet_id = "x"
  }
}
resource "azurerm_lb_backend_address_pool" "bp" {
  name = "bp"
  loadbalancer_id = azurerm_lb.lb.id
}
resource "azurerm_lb_rule" "r" {
  name = "r"
  loadbalancer_id = azurerm_lb.lb.id
  protocol = "Tcp"
  frontend_port = 5000
  backend_port = 80
  frontend_ip_configuration_name = "pub"
  backend_address_pool_ids = [azurerm_lb_backend_address_pool.bp.id]
}
