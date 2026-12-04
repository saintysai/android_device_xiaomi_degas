/*
 * Copyright (C) 2021 The Android Open Source Project
 * Copyright (C) 2022-2026 The LineageOS Project
 *
 * SPDX-License-Identifier: Apache-2.0
 */

#include <unistd.h>

#include <algorithm>
#include <array>
#include <cstdint>
#include <limits>
#include <memory>
#include <optional>
#include <string>
#include <string_view>

#include <android-base/file.h>
#include <android-base/logging.h>
#include <android-base/parseint.h>
#include <android-base/strings.h>
#include <android/binder_interface_utils.h>
#include <health-impl/Health.h>
#include <health/utils.h>

#ifndef CHARGER_FORCE_NO_UI
#define CHARGER_FORCE_NO_UI 0
#endif

#if !CHARGER_FORCE_NO_UI
#include <health-impl/ChargerUtils.h>
#endif

using aidl::android::hardware::health::BatteryStatus;
using aidl::android::hardware::health::HalHealthLoop;
using aidl::android::hardware::health::Health;
using aidl::android::hardware::health::HealthInfo;

#if !CHARGER_FORCE_NO_UI
using aidl::android::hardware::health::charger::ChargerCallback;
using aidl::android::hardware::health::charger::ChargerModeMain;
#endif

namespace {

constexpr const char* kInstanceName = "default";
constexpr std::string_view kChargerArg{"--charger"};

constexpr std::string_view kUsbVoltageNowPath = "/sys/class/power_supply/usb/voltage_now";
constexpr std::string_view kUsbInputCurrentNowPath =
        "/sys/class/power_supply/usb/input_current_now";
constexpr std::string_view kUsbCurrentNowPath = "/sys/class/power_supply/usb/current_now";
constexpr std::string_view kUsbApdoMaxPath = "/sys/class/power_supply/usb/apdo_max";
constexpr std::string_view kUsbQuickChargeTypePath =
        "/sys/class/power_supply/usb/quick_charge_type";
constexpr std::string_view kUsbRealTypePath = "/sys/class/power_supply/usb/real_type";
constexpr std::string_view kCpMasterVbusPath = "/sys/class/power_supply/cp_master/cp_vbus";
constexpr std::string_view kCpMasterIbusPath = "/sys/class/power_supply/cp_master/cp_ibus";
constexpr std::string_view kCpSlaveIbusPath = "/sys/class/power_supply/cp_slave/cp_ibus";
constexpr std::string_view kBatteryCurrentNowPath = "/sys/class/power_supply/battery/current_now";
constexpr std::string_view kBatteryVoltageNowPath = "/sys/class/power_supply/battery/voltage_now";
constexpr std::string_view kBatteryInputSuspendPath =
        "/sys/class/power_supply/battery/input_suspend";
constexpr std::string_view kBmsSohPath = "/sys/class/power_supply/bms/soh";
constexpr std::string_view kBatterySohPath = "/sys/class/power_supply/battery/soh";
constexpr std::string_view kBmsCycleCountPath = "/sys/class/power_supply/bms/cycle_count";
constexpr std::string_view kBatteryCycleCountPath = "/sys/class/power_supply/battery/cycle_count";

constexpr std::array<std::string_view, 2> kSohPaths = {
        kBmsSohPath,
        kBatterySohPath,
};
constexpr std::array<std::string_view, 2> kCycleCountPaths = {
        kBmsCycleCountPath,
        kBatteryCycleCountPath,
};

constexpr int64_t kMicroPerMilli = 1000LL;
constexpr int64_t kMicroPerUnit = 1'000'000LL;

constexpr int32_t kMinValidVbusUv = 3'000'000;
constexpr int32_t kMaxValidVbusUv = 22'000'000;
constexpr int32_t kDefaultVbusUv = 5'000'000;
constexpr int32_t kMinNominalVbusUv = 4'500'000;
constexpr int32_t kFastChargeVbusThresholdUv = 6'000'000;
constexpr int32_t kDefaultFastVbusUv = 9'000'000;
constexpr int32_t kHighPowerFastVbusUv = 11'000'000;

constexpr int32_t kMinValidBatUv = 2'000'000;
constexpr int32_t kMaxValidBatUv = 5'500'000;
constexpr int32_t kMinValidBatMv = 2000;
constexpr int32_t kMaxValidBatMv = 5500;

constexpr int32_t kIbusMaThreshold = 20000;
constexpr int32_t kCpActiveThresholdUa = 200'000;
constexpr int32_t kMinValidCurrentUa = 100'000;
constexpr int32_t kMaxValidCurrentUa = 15'000'000;
constexpr int32_t kDefaultUsbCurrentUa = 500'000;
constexpr int32_t kFloatChargerCurrentUa = 1'000'000;
constexpr int32_t kAcChargerCurrentUa = 1'500'000;

constexpr int32_t kDesignCapacityMahThreshold = 100'000;
constexpr uint32_t kMaxApdoWatts = 200;
constexpr int32_t kHighVoltageApdoThresholdW = 50;
constexpr int32_t kQcHighWatts = 27;
constexpr int32_t kFastAdapterDefaultWatts = 18;
constexpr int32_t kFullBatteryLevel = 100;
constexpr uint32_t kMinSohPercent = 1;
constexpr uint32_t kMaxSohPercent = 100;
constexpr uint32_t kMaxPlausibleCycleCount = 100'000;
constexpr int64_t kMaxPlausibleChargeTimeSecs = 12LL * 60 * 60;

std::optional<std::string> readSysfsString(std::string_view path) {
    std::string content;
    if (!android::base::ReadFileToString(std::string(path), &content, true)) {
        return std::nullopt;
    }
    std::string trimmed = android::base::Trim(content);
    if (trimmed.empty()) {
        return std::nullopt;
    }
    return trimmed;
}

template <typename IntT = int32_t>
std::optional<IntT> readSysfsInt(std::string_view path) {
    const auto content = readSysfsString(path);
    if (!content) {
        return std::nullopt;
    }
    IntT value{};
    if (!android::base::ParseInt(*content, &value)) {
        return std::nullopt;
    }
    return value;
}

template <typename UintT = uint32_t>
std::optional<UintT> readSysfsUint(std::string_view path) {
    const auto content = readSysfsString(path);
    if (!content) {
        return std::nullopt;
    }
    UintT value{};
    if (!android::base::ParseUint(*content, &value)) {
        return std::nullopt;
    }
    return value;
}

constexpr int32_t clampCurrentUa(int64_t ua) {
    return static_cast<int32_t>(std::clamp<int64_t>(ua, kMinValidCurrentUa, kMaxValidCurrentUa));
}

constexpr int32_t normalizeVoltageToUv(int32_t raw, int32_t minUv, int32_t maxUv) {
    if (raw <= 0) {
        return 0;
    }
    if (raw >= minUv && raw <= maxUv) {
        return raw;
    }
    const int64_t scaled = static_cast<int64_t>(raw) * kMicroPerMilli;
    if (scaled >= minUv && scaled <= maxUv) {
        return static_cast<int32_t>(scaled);
    }
    return 0;
}

constexpr int32_t normalizeCurrentToUa(int32_t raw, int32_t maThreshold, int32_t maxUa) {
    if (raw <= 0) {
        return 0;
    }
    const int64_t ua = (raw > maThreshold) ? static_cast<int64_t>(raw)
                                           : static_cast<int64_t>(raw) * kMicroPerMilli;
    return static_cast<int32_t>(std::min<int64_t>(ua, maxUa));
}

constexpr int64_t computePowerUw(int32_t voltageUv, int32_t currentUa) {
    if (voltageUv <= 0 || currentUa <= 0) {
        return 0;
    }
    return (static_cast<int64_t>(voltageUv) * currentUa) / kMicroPerUnit;
}

constexpr int32_t currentFromWattsAndUv(int32_t watts, int32_t voltageUv) {
    if (watts <= 0 || voltageUv <= 0) {
        return 0;
    }
    const int64_t ua = (static_cast<int64_t>(watts) * kMicroPerUnit * kMicroPerUnit) / voltageUv;
    return clampCurrentUa(ua);
}

template <size_t N>
std::optional<uint32_t> readFirstValidSysfsUint(const std::array<std::string_view, N>& paths,
                                                uint32_t minVal, uint32_t maxVal) {
    for (std::string_view path : paths) {
        if (const auto val = readSysfsUint(path); val && *val >= minVal && *val <= maxVal) {
            return val;
        }
    }
    return std::nullopt;
}

template <size_t N>
std::optional<std::string> findFirstReadablePath(const std::array<std::string_view, N>& paths) {
    for (std::string_view path : paths) {
        std::string pathStr(path);
        if (access(pathStr.c_str(), R_OK) == 0) {
            return pathStr;
        }
    }
    return std::nullopt;
}

template <typename S>
bool isPathEmpty(const S& s) {
    if constexpr (requires { s.empty(); }) {
        return s.empty();
    } else if constexpr (requires { s.isEmpty(); }) {
        return s.isEmpty();
    } else {
        return false;
    }
}

template <typename ConfigT>
void configureBmsSohPath([[maybe_unused]] ConfigT* config) {
    if constexpr (requires { config->batteryStateOfHealthPath = ""; }) {
        if (isPathEmpty(config->batteryStateOfHealthPath)) {
            if (const auto path = findFirstReadablePath(kSohPaths)) {
                config->batteryStateOfHealthPath = path->c_str();
            }
        }
    }
}

template <typename ConfigT>
void configureCycleCountPath([[maybe_unused]] ConfigT* config) {
    if constexpr (requires { config->batteryCycleCountPath = ""; }) {
        if (isPathEmpty(config->batteryCycleCountPath)) {
            if (const auto path = findFirstReadablePath(kCycleCountPaths)) {
                config->batteryCycleCountPath = path->c_str();
            }
        }
    }
}

template <typename InfoT>
void applyBatterySoh([[maybe_unused]] InfoT* info, [[maybe_unused]] int32_t soh) {
    if constexpr (requires { info->batteryHealthData->batteryStateOfHealth = soh; }) {
        if (!info->batteryHealthData.has_value()) {
            info->batteryHealthData.emplace();
        }
        const auto current = info->batteryHealthData->batteryStateOfHealth;
        if (current <= 0 || current > static_cast<int32_t>(kMaxSohPercent)) {
            info->batteryHealthData->batteryStateOfHealth = soh;
        }
    } else if constexpr (requires { info->batteryStateOfHealth = soh; }) {
        if (info->batteryStateOfHealth <= 0 ||
            info->batteryStateOfHealth > static_cast<int32_t>(kMaxSohPercent)) {
            info->batteryStateOfHealth = soh;
        }
    }
}

template <typename InfoT>
void applyBatteryCycleCount([[maybe_unused]] InfoT* info, [[maybe_unused]] int32_t cycleCount) {
    if constexpr (requires { info->batteryCycleCount = cycleCount; }) {
        if (info->batteryCycleCount < 0 || (info->batteryCycleCount == 0 && cycleCount > 0)) {
            info->batteryCycleCount = cycleCount;
        }
    }
}

class DegasHealth : public Health {
  public:
    using Health::Health;

  protected:
    void UpdateHealthInfo(HealthInfo* health_info) override {
        if (!health_info) {
            return;
        }

        if (health_info->batteryFullChargeDesignCapacityUah > 0 &&
            health_info->batteryFullChargeDesignCapacityUah < kDesignCapacityMahThreshold) {
            health_info->batteryFullChargeDesignCapacityUah *= static_cast<int32_t>(kMicroPerMilli);
        }

        const int64_t charge_time_secs = health_info->batteryChargeTimeToFullNowSeconds;
        const bool bogus_zero_time = charge_time_secs == 0 &&
                                     health_info->batteryStatus == BatteryStatus::CHARGING &&
                                     health_info->batteryLevel < kFullBatteryLevel;
        if (charge_time_secs > kMaxPlausibleChargeTimeSecs ||
            charge_time_secs < HealthInfo::BATTERY_CHARGE_TIME_TO_FULL_NOW_SECONDS_UNSUPPORTED ||
            bogus_zero_time) {
            health_info->batteryChargeTimeToFullNowSeconds =
                    HealthInfo::BATTERY_CHARGE_TIME_TO_FULL_NOW_SECONDS_UNSUPPORTED;
        }

        if (const auto soh_pct =
                    readFirstValidSysfsUint(kSohPaths, kMinSohPercent, kMaxSohPercent)) {
            applyBatterySoh(health_info, static_cast<int32_t>(*soh_pct));
        }

        if (const auto cycle_count =
                    readFirstValidSysfsUint(kCycleCountPaths, 0, kMaxPlausibleCycleCount)) {
            applyBatteryCycleCount(health_info, static_cast<int32_t>(*cycle_count));
        }

        if (!health_info->chargerAcOnline && !health_info->chargerUsbOnline) {
            return;
        }

        if (const auto input_suspend = readSysfsInt(kBatteryInputSuspendPath);
            input_suspend && *input_suspend != 0) {
            health_info->maxChargingVoltageMicrovolts = 0;
            health_info->maxChargingCurrentMicroamps = 0;
            return;
        }

        if (health_info->batteryStatus == BatteryStatus::DISCHARGING) {
            return;
        }

        int64_t cp_ibus_total_ua = 0;
        if (const auto master_ibus = readSysfsInt(kCpMasterIbusPath);
            master_ibus && *master_ibus > 0) {
            cp_ibus_total_ua +=
                    normalizeCurrentToUa(*master_ibus, kIbusMaThreshold, kMaxValidCurrentUa);
        }
        if (const auto slave_ibus = readSysfsInt(kCpSlaveIbusPath); slave_ibus && *slave_ibus > 0) {
            cp_ibus_total_ua +=
                    normalizeCurrentToUa(*slave_ibus, kIbusMaThreshold, kMaxValidCurrentUa);
        }
        const int32_t cp_ibus_ua =
                static_cast<int32_t>(std::min<int64_t>(cp_ibus_total_ua, kMaxValidCurrentUa));

        int32_t pmic_ibus_ua = 0;
        if (const auto usb_in_curr = readSysfsInt(kUsbInputCurrentNowPath);
            usb_in_curr && *usb_in_curr > 0) {
            pmic_ibus_ua = normalizeCurrentToUa(*usb_in_curr, kIbusMaThreshold, kMaxValidCurrentUa);
        } else if (const auto usb_curr = readSysfsInt(kUsbCurrentNowPath);
                   usb_curr && *usb_curr > 0) {
            pmic_ibus_ua = normalizeCurrentToUa(*usb_curr, kIbusMaThreshold, kMaxValidCurrentUa);
        }

        const bool cp_active = (cp_ibus_ua > kCpActiveThresholdUa);
        const int32_t live_ibus_ua = cp_active ? cp_ibus_ua : pmic_ibus_ua;

        int32_t usb_vbus_uv = 0;
        if (const auto usb_vbus = readSysfsInt(kUsbVoltageNowPath)) {
            usb_vbus_uv = normalizeVoltageToUv(*usb_vbus, kMinValidVbusUv, kMaxValidVbusUv);
        }
        int32_t cp_vbus_uv = 0;
        if (const auto cp_vbus = readSysfsInt(kCpMasterVbusPath)) {
            cp_vbus_uv = normalizeVoltageToUv(*cp_vbus, kMinValidVbusUv, kMaxValidVbusUv);
        }
        int32_t vbus_uv = 0;
        if (cp_active && cp_vbus_uv > 0) {
            vbus_uv = cp_vbus_uv;
        } else if (usb_vbus_uv > 0) {
            vbus_uv = usb_vbus_uv;
        } else if (cp_vbus_uv > 0) {
            vbus_uv = cp_vbus_uv;
        }

        int32_t bat_chg_ua = 0;
        if (const auto bat_curr = readSysfsInt(kBatteryCurrentNowPath);
            bat_curr && *bat_curr < 0 && *bat_curr > std::numeric_limits<int32_t>::min()) {
            bat_chg_ua = std::min(-(*bat_curr), kMaxValidCurrentUa);
        }
        int32_t bat_v_uv = 0;
        if (const auto bat_v = readSysfsInt(kBatteryVoltageNowPath)) {
            bat_v_uv = normalizeVoltageToUv(*bat_v, kMinValidBatUv, kMaxValidBatUv);
        }
        if (bat_v_uv == 0 && health_info->batteryVoltageMillivolts >= kMinValidBatMv &&
            health_info->batteryVoltageMillivolts <= kMaxValidBatMv) {
            bat_v_uv = health_info->batteryVoltageMillivolts * static_cast<int32_t>(kMicroPerMilli);
        }

        const int64_t p_in_uw = computePowerUw(vbus_uv, live_ibus_ua);
        const int64_t p_bat_uw = computePowerUw(bat_v_uv, bat_chg_ua);

        int32_t live_v_uv = 0;
        int32_t live_i_ua = 0;
        int64_t live_p_uw = 0;
        if (p_in_uw >= p_bat_uw && p_in_uw > 0) {
            live_v_uv = vbus_uv;
            live_i_ua = live_ibus_ua;
            live_p_uw = p_in_uw;
        } else if (p_bat_uw > 0) {
            if (vbus_uv >= kMinNominalVbusUv) {
                live_v_uv = vbus_uv;
                live_i_ua = clampCurrentUa((p_bat_uw * kMicroPerUnit) / vbus_uv);
            } else {
                live_v_uv = bat_v_uv;
                live_i_ua = bat_chg_ua;
            }
            live_p_uw = p_bat_uw;
        }

        int32_t apdo_max_w = 0;
        if (const auto apdo = readSysfsUint(kUsbApdoMaxPath);
            apdo && *apdo > 0 && *apdo <= kMaxApdoWatts) {
            apdo_max_w = static_cast<int32_t>(*apdo);
        }
        uint32_t qc_type = 0;
        if (const auto qc = readSysfsUint(kUsbQuickChargeTypePath); qc && *qc > 0) {
            qc_type = *qc;
        }
        const std::string real_type = readSysfsString(kUsbRealTypePath).value_or(std::string{});

        const bool is_fast_adapter = (apdo_max_w > 0) || (qc_type >= 1) ||
                                     (real_type == "USB_PD") || (real_type == "HVCHG") ||
                                     real_type.starts_with("USB_HVDCP");

        int32_t cap_v_uv = (vbus_uv >= kMinNominalVbusUv) ? vbus_uv : kDefaultVbusUv;
        int32_t cap_i_ua = kDefaultUsbCurrentUa;

        if (apdo_max_w > 0) {
            cap_v_uv = (vbus_uv >= kFastChargeVbusThresholdUv)
                               ? vbus_uv
                               : ((apdo_max_w >= kHighVoltageApdoThresholdW) ? kHighPowerFastVbusUv
                                                                             : kDefaultFastVbusUv);
            cap_i_ua = currentFromWattsAndUv(apdo_max_w, cap_v_uv);
        } else if (qc_type >= 2) {
            cap_v_uv = (vbus_uv >= kFastChargeVbusThresholdUv) ? vbus_uv : kDefaultFastVbusUv;
            cap_i_ua = currentFromWattsAndUv(kQcHighWatts, cap_v_uv);
        } else if (is_fast_adapter) {
            cap_v_uv = (vbus_uv >= kFastChargeVbusThresholdUv) ? vbus_uv : kDefaultFastVbusUv;
            cap_i_ua = currentFromWattsAndUv(kFastAdapterDefaultWatts, cap_v_uv);
        } else if (real_type == "DCP" || real_type == "CDP" || health_info->chargerAcOnline) {
            cap_i_ua = kAcChargerCurrentUa;
        } else if (real_type == "USB_FLOAT") {
            cap_i_ua = kFloatChargerCurrentUa;
        }

        const int64_t cap_p_uw = computePowerUw(cap_v_uv, cap_i_ua);
        if (health_info->batteryStatus == BatteryStatus::CHARGING && live_v_uv > 0 &&
            live_i_ua > 0 && live_p_uw > cap_p_uw) {
            health_info->maxChargingVoltageMicrovolts = live_v_uv;
            health_info->maxChargingCurrentMicroamps = clampCurrentUa(live_i_ua);
        } else {
            health_info->maxChargingVoltageMicrovolts = cap_v_uv;
            health_info->maxChargingCurrentMicroamps = clampCurrentUa(cap_i_ua);
        }
    }
};

}

#if !CHARGER_FORCE_NO_UI
namespace aidl::android::hardware::health {
class ChargerCallbackImpl : public ChargerCallback {
  public:
    using ChargerCallback::ChargerCallback;
    bool ChargerEnableSuspend() override { return true; }
};
}
#endif

int main(int argc, char** argv) {
    const bool is_charger = (argc >= 2 && argv[1] != nullptr && argv[1] == kChargerArg);
#ifdef __ANDROID_RECOVERY__
    android::base::InitLogging(argv, &android::base::KernelLogger);
#else
    if (is_charger) {
        android::base::InitLogging(argv, &android::base::KernelLogger);
    }
#endif

    auto config = std::make_unique<healthd_config>();
    ::android::hardware::health::InitHealthdConfig(config.get());
    configureBmsSohPath(config.get());
    configureCycleCountPath(config.get());
    auto binder = ndk::SharedRefBase::make<DegasHealth>(kInstanceName, std::move(config));

    if (is_charger) {
#if !CHARGER_FORCE_NO_UI
        return ChargerModeMain(
                binder,
                std::make_shared<aidl::android::hardware::health::ChargerCallbackImpl>(binder));
#endif
        LOG(INFO) << "Starting charger mode without UI.";
    } else {
        LOG(INFO) << "Starting degas health HAL.";
    }

    auto hal_health_loop = std::make_shared<HalHealthLoop>(binder, binder);
    return hal_health_loop->StartLoop();
}
