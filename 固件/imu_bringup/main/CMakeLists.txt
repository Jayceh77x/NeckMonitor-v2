set(network_config_dir "${CMAKE_BINARY_DIR}/generated")
if(CMAKE_BUILD_EARLY_EXPANSION)
    idf_component_register(REQUIRES esp_pm esp_driver_i2c esp_driver_usb_serial_jtag esp_timer esp_wifi esp_event esp_netif nvs_flash lwip mbedtls espressif__mqtt esp_hw_support vfs)
    return()
endif()
file(MAKE_DIRECTORY "${network_config_dir}")
add_custom_target(imu_network_config
    COMMAND "${PYTHON}" "${CMAKE_CURRENT_LIST_DIR}/../tools/generate_network_config.py"
            --env "${CMAKE_CURRENT_LIST_DIR}/../.env"
            --output "${network_config_dir}/network_config.h"
    BYPRODUCTS "${network_config_dir}/network_config.h"
    VERBATIM)
idf_component_register(SRCS "main.c" "posture.c" "network.c" "iotda.c" "features.c" "telemetry.c" "power.c"
                       INCLUDE_DIRS "." "${network_config_dir}"
                       REQUIRES esp_pm esp_driver_i2c esp_driver_usb_serial_jtag esp_timer esp_wifi esp_event esp_netif nvs_flash lwip mbedtls espressif__mqtt esp_hw_support vfs)
add_dependencies(${COMPONENT_LIB} imu_network_config)
