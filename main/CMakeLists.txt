idf_component_register(SRCS "bridge.c" "settings.c" "web.c" INCLUDE_DIRS "."
    REQUIRES esp_wifi esp_event esp_netif nvs_flash esp_driver_uart esp_driver_gpio esp_http_server bootloader_support lwip
    EMBED_FILES "index.html")
