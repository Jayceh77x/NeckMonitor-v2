idf_component_register(SRCS "ble_wifi.c"
                       INCLUDE_DIRS "."
                       REQUIRES esp_wifi
                       PRIV_REQUIRES esp_driver_gpio esp_event esp_hw_support nvs_flash espressif__network_provisioning)
