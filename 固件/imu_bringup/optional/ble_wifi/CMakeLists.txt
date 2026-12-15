idf_build_get_property(capture NECKMONITOR_CAPTURE)
set(srcs "ble_wifi.c")
if(capture)
    list(APPEND srcs "capture.c" "capture_store.c")
endif()
idf_component_register(SRCS ${srcs}
                       INCLUDE_DIRS "."
                       REQUIRES esp_wifi
                       PRIV_REQUIRES esp_driver_gpio esp_event esp_hw_support nvs_flash espressif__network_provisioning
                                     esp_timer esp_rom esp_partition protocomm)
if(capture AND NOT CMAKE_BUILD_EARLY_EXPANSION)
    target_compile_definitions(${COMPONENT_LIB} PUBLIC NM_CAPTURE=1)
endif()
