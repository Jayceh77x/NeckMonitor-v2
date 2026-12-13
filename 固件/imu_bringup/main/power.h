#pragma once
#include <stdbool.h>
#include "esp_err.h"

esp_err_t power_start(void);
bool power_is_eco(void);
bool power_diagnostics_enabled(void);
void power_set_diagnostics(bool enabled);
void power_print_status(void);
