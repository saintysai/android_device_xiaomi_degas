/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

#define LOG_TAG "mtkaudiohalservice"

#include <dlfcn.h>
#include <signal.h>

#include <array>
#include <cstddef>
#include <cstdint>
#include <memory>
#include <string>
#include <string_view>

#include <android-base/logging.h>
#include <android/binder_manager.h>
#include <android/binder_process.h>
#include <android/binder_status.h>
#include <binder/ProcessState.h>
#include <cutils/properties.h>
#include <hidl/HidlTransportSupport.h>
#include <hidl/LegacySupport.h>
#include <hwbinder/ProcessState.h>
#include <log/log.h>

#include "MtkAudio.h"
#include "SoundTriggerHw.h"

using namespace android::hardware;
using android::OK;

using ::aidl::android::hardware::soundtrigger3::SoundTriggerHw;
using ::aidl::vendor::mediatek::hardware::audio::MtkAudio;

namespace {

constexpr int32_t kDefaultHwBinderMmapSizeKb = -1;
constexpr int32_t kMaxHwBinderMmapSizeKb = 16384;
constexpr size_t kBytesPerKib = 1024;
constexpr uint32_t kNdkBinderMaxThreads = 4;
constexpr size_t kHwBinderMaxThreads = 16;

constexpr const char* kVndBinderDriver = "/dev/vndbinder";
constexpr const char* kHwBinderMmapSizeProp = "persist.vendor.audio.service.hwbinder.size_kbyte";
constexpr std::string_view kDefaultInstanceSuffix = "/default";
constexpr std::string_view kSharedLibSuffix = ".so";

struct MandatoryHidlInterface {
    const char* familyName;
    const char* descriptor;
};

struct ExternalServiceSpec {
    std::string_view libraryName;
    const char* factorySymbol;
};

constexpr std::array<MandatoryHidlInterface, 2> kMandatoryInterfaces = {{
        {"Audio Core API", "android.hardware.audio@7.1::IDevicesFactory"},
        {"Audio Effect API", "android.hardware.audio.effect@7.0::IEffectsFactory"},
}};

constexpr std::array<ExternalServiceSpec, 1> kOptionalExternalServices = {{
        {"android.hardware.bluetooth.audio-impl", "createIBluetoothAudioProviderFactory"},
}};

struct DlCloser {
    void operator()(void* handle) const noexcept {
        if (handle != nullptr) {
            dlclose(handle);
        }
    }
};

using ScopedDlHandle = std::unique_ptr<void, DlCloser>;

bool registerExternalServiceImplementation(const ExternalServiceSpec& spec) {
    dlerror();
    std::string libPath(spec.libraryName);
    libPath.append(kSharedLibSuffix);

    ScopedDlHandle handle(dlopen(libPath.c_str(), RTLD_LAZY));
    if (handle == nullptr) {
        const char* error = dlerror();
        ALOGE("Failed to dlopen %s: %s", libPath.c_str(),
              error != nullptr ? error : "unknown error");
        return false;
    }

    dlerror();
    using FactoryFn = binder_status_t (*)();
    auto factoryFunction = reinterpret_cast<FactoryFn>(dlsym(handle.get(), spec.factorySymbol));
    if (factoryFunction == nullptr) {
        const char* error = dlerror();
        ALOGE("Factory function %s not found in %s: %s", spec.factorySymbol, libPath.c_str(),
              error != nullptr ? error : "unknown error");
        return false;
    }

    const binder_status_t status = factoryFunction();
    if (status != STATUS_OK) {
        ALOGE("Factory function %s in %s returned error: status=%d", spec.factorySymbol,
              libPath.c_str(), static_cast<int>(status));
        return false;
    }

    (void)handle.release();
    return true;
}

template <typename ServiceT>
binder_status_t registerAidlService() {
    std::shared_ptr<ServiceT> service = ndk::SharedRefBase::make<ServiceT>();
    if (service == nullptr) {
        ALOGE("Failed to allocate %s", ServiceT::descriptor);
        return STATUS_NO_MEMORY;
    }

    const auto binder = service->asBinder();
    if (binder.get() == nullptr) {
        ALOGE("Failed to acquire binder for %s", ServiceT::descriptor);
        return STATUS_UNEXPECTED_NULL;
    }

    std::string instance(ServiceT::descriptor);
    instance.append(kDefaultInstanceSuffix);
    const binder_status_t status = AServiceManager_addService(binder.get(), instance.c_str());
    if (status != STATUS_OK) {
        ALOGE("Failed to register %s: status=%d", instance.c_str(), static_cast<int>(status));
        return status;
    }

    ALOGI("Registered %s", instance.c_str());
    return STATUS_OK;
}

}

int main(int, char*[]) {
    signal(SIGPIPE, SIG_IGN);

    if (::android::ProcessState::isVndservicemanagerEnabled()) {
        if (const auto vndProcess = ::android::ProcessState::initWithDriver(kVndBinderDriver);
            vndProcess != nullptr) {
            vndProcess->startThreadPool();
        } else {
            ALOGW("Failed to initialize vndbinder driver %s", kVndBinderDriver);
        }
    }

    if (!ABinderProcess_setThreadPoolMaxThreadCount(kNdkBinderMaxThreads)) {
        ALOGW("Failed to set NDK binder max thread count to %u", kNdkBinderMaxThreads);
    }
    ABinderProcess_startThreadPool();

    const int32_t mmapSizeKb =
            property_get_int32(kHwBinderMmapSizeProp, kDefaultHwBinderMmapSizeKb);
    if (mmapSizeKb > 0 && mmapSizeKb <= kMaxHwBinderMmapSizeKb) {
        ALOGD("Configuring hwbinder with mmap size %d KBytes", mmapSizeKb);
        ProcessState::initWithMmapSize(static_cast<size_t>(mmapSizeKb) * kBytesPerKib);
    } else if (mmapSizeKb > kMaxHwBinderMmapSizeKb) {
        ALOGW("Ignoring out-of-range hwbinder mmap size %d KBytes (max %d)", mmapSizeKb,
              kMaxHwBinderMmapSizeKb);
    }
    configureRpcThreadpool(kHwBinderMaxThreads, true);

    for (const auto& iface : kMandatoryInterfaces) {
        LOG_ALWAYS_FATAL_IF(registerPassthroughServiceImplementation(iface.descriptor) != OK,
                            "Could not register %s (%s)", iface.familyName, iface.descriptor);
    }

    for (const auto& spec : kOptionalExternalServices) {
        if (registerExternalServiceImplementation(spec)) {
            ALOGI("%s() from %.*s success", spec.factorySymbol,
                  static_cast<int>(spec.libraryName.size()), spec.libraryName.data());
        } else {
            ALOGW("%s() from %.*s failed", spec.factorySymbol,
                  static_cast<int>(spec.libraryName.size()), spec.libraryName.data());
        }
    }

    CHECK_EQ(registerAidlService<SoundTriggerHw>(), STATUS_OK);
    CHECK_EQ(registerAidlService<MtkAudio>(), STATUS_OK);

    joinRpcThreadpool();
    return 0;
}
