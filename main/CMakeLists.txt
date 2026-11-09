idf_component_register(SRCS "fc_control.c" "bridge.c" "diagnostics.c" "notes.c" "management.c" "settings.c" "web.c" "ota.c" "discovery.c" "destinations.c" "destination_host.c" "device_name.c" INCLUDE_DIRS "."
    REQUIRES esp_partition mdns mbedtls esp_wifi esp_event esp_netif nvs_flash esp_driver_uart esp_driver_gpio esp_http_server bootloader_support lwip app_update esp_timer
    EMBED_FILES "index.html")
