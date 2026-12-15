set(network_config_dir "${CMAKE_BINARY_DIR}/generated")
set(network_dependencies esp_pm esp_driver_i2c esp_driver_usb_serial_jtag esp_timer esp_wifi esp_event
    esp_netif nvs_flash lwip mbedtls espressif__mqtt esp_hw_support vfs)
idf_build_get_property(ble_enabled NECKMONITOR_BLE)
if(ble_enabled)
    list(APPEND network_dependencies ble_wifi)
    set(network_config_flags --ble)
endif()
if(CMAKE_BUILD_EARLY_EXPANSION)
    idf_component_register(REQUIRES ${network_dependencies})
    return()
endif()
set(NECKMONITOR_ENV_FILE "${CMAKE_CURRENT_LIST_DIR}/../.env" CACHE FILEPATH
    "Private device configuration used for this build")
file(MAKE_DIRECTORY "${network_config_dir}")
add_custom_target(imu_network_config
    COMMAND "${PYTHON}" "${CMAKE_CURRENT_LIST_DIR}/../tools/generate_network_config.py"
            --env "${NECKMONITOR_ENV_FILE}" ${network_config_flags}
            --output "${network_config_dir}/network_config.h"
    BYPRODUCTS "${network_config_dir}/network_config.h"
    VERBATIM)
idf_component_register(SRCS "main.c" "posture.c" "network.c" "iotda.c" "features.c" "outbox.c" "telemetry.c" "power.c" "imu_recovery.c" "manual_sync.c"
                       INCLUDE_DIRS "." "${network_config_dir}"
                       REQUIRES ${network_dependencies})
add_dependencies(${COMPONENT_LIB} imu_network_config)
