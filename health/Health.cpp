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

struct ChargingPoint {
    int32_t voltageUv{0};
    int32_t currentUa{0};
    int64_t powerUw{0};
};

struct LiveChargingTelemetry {
    int32_t vbusUv{0};
    ChargingPoint live{};
};

void normalizeHealthMetrics(HealthInfo* healthInfo) {
    if (healthInfo->batteryFullChargeDesignCapacityUah > 0 &&
        healthInfo->batteryFullChargeDesignCapacityUah < kDesignCapacityMahThreshold) {
        healthInfo->batteryFullChargeDesignCapacityUah *= static_cast<int32_t>(kMicroPerMilli);
    }

    const int64_t chargeTimeSecs = healthInfo->batteryChargeTimeToFullNowSeconds;
    const bool bogusZeroTime = chargeTimeSecs == 0 &&
                               healthInfo->batteryStatus == BatteryStatus::CHARGING &&
                               healthInfo->batteryLevel < kFullBatteryLevel;
    if (chargeTimeSecs > kMaxPlausibleChargeTimeSecs ||
        chargeTimeSecs < HealthInfo::BATTERY_CHARGE_TIME_TO_FULL_NOW_SECONDS_UNSUPPORTED ||
        bogusZeroTime) {
        healthInfo->batteryChargeTimeToFullNowSeconds =
                HealthInfo::BATTERY_CHARGE_TIME_TO_FULL_NOW_SECONDS_UNSUPPORTED;
    }

    if (const auto sohPct = readFirstValidSysfsUint(kSohPaths, kMinSohPercent, kMaxSohPercent)) {
        applyBatterySoh(healthInfo, static_cast<int32_t>(*sohPct));
    }

    if (const auto cycleCount =
                readFirstValidSysfsUint(kCycleCountPaths, 0, kMaxPlausibleCycleCount)) {
        applyBatteryCycleCount(healthInfo, static_cast<int32_t>(*cycleCount));
    }
}

LiveChargingTelemetry readLiveChargingTelemetry(const HealthInfo& healthInfo) {
    int64_t cpIbusTotalUa = 0;
    if (const auto masterIbus = readSysfsInt(kCpMasterIbusPath); masterIbus && *masterIbus > 0) {
        cpIbusTotalUa += normalizeCurrentToUa(*masterIbus, kIbusMaThreshold, kMaxValidCurrentUa);
    }
    if (const auto slaveIbus = readSysfsInt(kCpSlaveIbusPath); slaveIbus && *slaveIbus > 0) {
        cpIbusTotalUa += normalizeCurrentToUa(*slaveIbus, kIbusMaThreshold, kMaxValidCurrentUa);
    }
    const int32_t cpIbusUa =
            static_cast<int32_t>(std::min<int64_t>(cpIbusTotalUa, kMaxValidCurrentUa));

    int32_t pmicIbusUa = 0;
    if (const auto usbInCurr = readSysfsInt(kUsbInputCurrentNowPath);
        usbInCurr && *usbInCurr > 0) {
        pmicIbusUa = normalizeCurrentToUa(*usbInCurr, kIbusMaThreshold, kMaxValidCurrentUa);
    } else if (const auto usbCurr = readSysfsInt(kUsbCurrentNowPath); usbCurr && *usbCurr > 0) {
        pmicIbusUa = normalizeCurrentToUa(*usbCurr, kIbusMaThreshold, kMaxValidCurrentUa);
    }

    const bool cpActive = (cpIbusUa > kCpActiveThresholdUa);
    const int32_t liveIbusUa = cpActive ? cpIbusUa : pmicIbusUa;

    int32_t usbVbusUv = 0;
    if (const auto usbVbus = readSysfsInt(kUsbVoltageNowPath)) {
        usbVbusUv = normalizeVoltageToUv(*usbVbus, kMinValidVbusUv, kMaxValidVbusUv);
    }
    int32_t cpVbusUv = 0;
    if (const auto cpVbus = readSysfsInt(kCpMasterVbusPath)) {
        cpVbusUv = normalizeVoltageToUv(*cpVbus, kMinValidVbusUv, kMaxValidVbusUv);
    }

    int32_t vbusUv = 0;
    if (cpActive && cpVbusUv > 0) {
        vbusUv = cpVbusUv;
    } else if (usbVbusUv > 0) {
        vbusUv = usbVbusUv;
    } else if (cpVbusUv > 0) {
        vbusUv = cpVbusUv;
    }

    int32_t batChgUa = 0;
    if (const auto batCurr = readSysfsInt(kBatteryCurrentNowPath);
        batCurr && *batCurr < 0 && *batCurr > std::numeric_limits<int32_t>::min()) {
        batChgUa = std::min(-(*batCurr), kMaxValidCurrentUa);
    }
    int32_t batVUv = 0;
    if (const auto batV = readSysfsInt(kBatteryVoltageNowPath)) {
        batVUv = normalizeVoltageToUv(*batV, kMinValidBatUv, kMaxValidBatUv);
    }
    if (batVUv == 0 && healthInfo.batteryVoltageMillivolts >= kMinValidBatMv &&
        healthInfo.batteryVoltageMillivolts <= kMaxValidBatMv) {
        batVUv = healthInfo.batteryVoltageMillivolts * static_cast<int32_t>(kMicroPerMilli);
    }

    const int64_t pInUw = computePowerUw(vbusUv, liveIbusUa);
    const int64_t pBatUw = computePowerUw(batVUv, batChgUa);

    LiveChargingTelemetry telemetry{};
    telemetry.vbusUv = vbusUv;
    if (pInUw >= pBatUw && pInUw > 0) {
        telemetry.live = {vbusUv, liveIbusUa, pInUw};
    } else if (pBatUw > 0) {
        if (vbusUv >= kMinNominalVbusUv) {
            telemetry.live = {vbusUv, clampCurrentUa((pBatUw * kMicroPerUnit) / vbusUv), pBatUw};
        } else {
            telemetry.live = {batVUv, batChgUa, pBatUw};
        }
    }
    return telemetry;
}

ChargingPoint computeAdapterCapability(int32_t vbusUv, bool acOnline) {
    int32_t apdoMaxW = 0;
    if (const auto apdo = readSysfsUint(kUsbApdoMaxPath);
        apdo && *apdo > 0 && *apdo <= kMaxApdoWatts) {
        apdoMaxW = static_cast<int32_t>(*apdo);
    }
    uint32_t qcType = 0;
    if (const auto qc = readSysfsUint(kUsbQuickChargeTypePath); qc && *qc > 0) {
        qcType = *qc;
    }
    const std::string realType = readSysfsString(kUsbRealTypePath).value_or(std::string{});

    const bool isFastAdapter = (apdoMaxW > 0) || (qcType >= 1) || (realType == "USB_PD") ||
                               (realType == "HVCHG") || realType.starts_with("USB_HVDCP");

    int32_t capVUv = (vbusUv >= kMinNominalVbusUv) ? vbusUv : kDefaultVbusUv;
    int32_t capIUa = kDefaultUsbCurrentUa;

    if (apdoMaxW > 0) {
        capVUv = (vbusUv >= kFastChargeVbusThresholdUv)
                         ? vbusUv
                         : ((apdoMaxW >= kHighVoltageApdoThresholdW) ? kHighPowerFastVbusUv
                                                                     : kDefaultFastVbusUv);
        capIUa = currentFromWattsAndUv(apdoMaxW, capVUv);
    } else if (qcType >= 2) {
        capVUv = (vbusUv >= kFastChargeVbusThresholdUv) ? vbusUv : kDefaultFastVbusUv;
        capIUa = currentFromWattsAndUv(kQcHighWatts, capVUv);
    } else if (isFastAdapter) {
        capVUv = (vbusUv >= kFastChargeVbusThresholdUv) ? vbusUv : kDefaultFastVbusUv;
        capIUa = currentFromWattsAndUv(kFastAdapterDefaultWatts, capVUv);
    } else if (realType == "DCP" || realType == "CDP" || acOnline) {
        capIUa = kAcChargerCurrentUa;
    } else if (realType == "USB_FLOAT") {
        capIUa = kFloatChargerCurrentUa;
    }

    return {capVUv, capIUa, computePowerUw(capVUv, capIUa)};
}

void updateChargingCapabilities(HealthInfo* healthInfo) {
    if (!healthInfo->chargerAcOnline && !healthInfo->chargerUsbOnline) {
        return;
    }

    if (const auto inputSuspend = readSysfsInt(kBatteryInputSuspendPath);
        inputSuspend && *inputSuspend != 0) {
        healthInfo->maxChargingVoltageMicrovolts = 0;
        healthInfo->maxChargingCurrentMicroamps = 0;
        return;
    }

    if (healthInfo->batteryStatus == BatteryStatus::DISCHARGING) {
        return;
    }

    const LiveChargingTelemetry telemetry = readLiveChargingTelemetry(*healthInfo);
    const ChargingPoint adapterCap =
            computeAdapterCapability(telemetry.vbusUv, healthInfo->chargerAcOnline);

    if (healthInfo->batteryStatus == BatteryStatus::CHARGING && telemetry.live.voltageUv > 0 &&
        telemetry.live.currentUa > 0 && telemetry.live.powerUw > adapterCap.powerUw) {
        healthInfo->maxChargingVoltageMicrovolts = telemetry.live.voltageUv;
        healthInfo->maxChargingCurrentMicroamps = clampCurrentUa(telemetry.live.currentUa);
    } else {
        healthInfo->maxChargingVoltageMicrovolts = adapterCap.voltageUv;
        healthInfo->maxChargingCurrentMicroamps = clampCurrentUa(adapterCap.currentUa);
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
        normalizeHealthMetrics(health_info);
        updateChargingCapabilities(health_info);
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
