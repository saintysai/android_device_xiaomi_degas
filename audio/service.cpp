/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

#define LOG_TAG "mtkaudiohalservice"

#include <dlfcn.h>
#include <signal.h>

#include <cstddef>
#include <cstdint>
#include <memory>
#include <string>
#include <utility>
#include <vector>

#include <android-base/logging.h>
#include <android/binder_manager.h>
#include <android/binder_process.h>
#include <binder/ProcessState.h>
#include <cutils/properties.h>
#include <hidl/HidlTransportSupport.h>
#include <hidl/LegacySupport.h>
#include <hwbinder/ProcessState.h>

#include "MtkAudio.h"
#include "SoundTriggerHw.h"

using namespace android::hardware;
using android::OK;

using InterfacesList = std::vector<std::string>;

using ::aidl::android::hardware::soundtrigger3::SoundTriggerHw;
using ::aidl::vendor::mediatek::hardware::audio::MtkAudio;

namespace {
constexpr int32_t kMaxHwBinderMmapSizeKb = 16384;
constexpr uint32_t kNdkBinderMaxThreads = 4;

template <class Iter>
bool registerMandatoryPassthroughServiceImplementations(Iter first, Iter last) {
    bool ret = false;
    for (; first != last; ++first) {
        ret |= (registerPassthroughServiceImplementation(*first) == OK);
    }
    return ret;
}

bool registerExternalServiceImplementation(const std::string& libName,
                                           const std::string& funcName) {
    constexpr int dlMode = RTLD_LAZY;
    dlerror();
    const std::string libPath = libName + ".so";
    void* handle = dlopen(libPath.c_str(), dlMode);
    if (handle == nullptr) {
        const char* error = dlerror();
        ALOGE("Failed to dlopen %s: %s", libPath.c_str(),
              error != nullptr ? error : "unknown error");
        return false;
    }

    using FactoryFn = binder_status_t (*)();
    FactoryFn factoryFunction = reinterpret_cast<FactoryFn>(dlsym(handle, funcName.c_str()));
    if (factoryFunction == nullptr) {
        const char* error = dlerror();
        ALOGE("Factory function %s not found in %s: %s", funcName.c_str(), libPath.c_str(),
              error != nullptr ? error : "unknown error");
        dlclose(handle);
        return false;
    }

    if ((*factoryFunction)() != STATUS_OK) {
        ALOGE("Factory function %s in %s returned error", funcName.c_str(), libPath.c_str());
        dlclose(handle);
        return false;
    }

    return true;
}

}  // namespace

int main(int /*argc*/, char* /*argv*/[]) {
    signal(SIGPIPE, SIG_IGN);

    if (::android::ProcessState::isVndservicemanagerEnabled()) {
        ::android::ProcessState::initWithDriver("/dev/vndbinder");
        ::android::ProcessState::self()->startThreadPool();
    }

    ABinderProcess_setThreadPoolMaxThreadCount(kNdkBinderMaxThreads);
    ABinderProcess_startThreadPool();

    const int32_t defaultValue = -1;
    const int32_t value =
            property_get_int32("persist.vendor.audio.service.hwbinder.size_kbyte", defaultValue);
    if (value > 0 && value <= kMaxHwBinderMmapSizeKb) {
        ALOGD("Configuring hwbinder with mmap size %d KBytes", value);
        ProcessState::initWithMmapSize(static_cast<size_t>(value) * 1024);
    }
    configureRpcThreadpool(16, true);

    const std::vector<InterfacesList> mandatoryInterfaces = {
            {
                    "Audio Core API",
                    "android.hardware.audio@7.1::IDevicesFactory",
            },
            {
                    "Audio Effect API",
                    "android.hardware.audio.effect@7.0::IEffectsFactory",
            },
    };

    const std::vector<std::pair<std::string, std::string>> optionalInterfaceSharedLibs = {
            {
                    "android.hardware.bluetooth.audio-impl",
                    "createIBluetoothAudioProviderFactory",
            },
    };

    for (const auto& listIter : mandatoryInterfaces) {
        auto iter = listIter.begin();
        const std::string& interfaceFamilyName = *iter++;
        LOG_ALWAYS_FATAL_IF(
                !registerMandatoryPassthroughServiceImplementations(iter, listIter.end()),
                "Could not register %s", interfaceFamilyName.c_str());
    }

    for (const auto& interfacePair : optionalInterfaceSharedLibs) {
        const std::string& libraryName = interfacePair.first;
        const std::string& interfaceLoaderFuncName = interfacePair.second;
        if (registerExternalServiceImplementation(libraryName, interfaceLoaderFuncName)) {
            ALOGI("%s() from %s success", interfaceLoaderFuncName.c_str(), libraryName.c_str());
        } else {
            ALOGW("%s() from %s failed", interfaceLoaderFuncName.c_str(), libraryName.c_str());
        }
    }

    std::shared_ptr<SoundTriggerHw> mtkSoundTriggerHw = ndk::SharedRefBase::make<SoundTriggerHw>();
    const std::string soundTriggerHw_instance =
            std::string() + SoundTriggerHw::descriptor + "/default";
    const binder_status_t soundTriggerHw_status = AServiceManager_addService(
            mtkSoundTriggerHw->asBinder().get(), soundTriggerHw_instance.c_str());
    CHECK_EQ(soundTriggerHw_status, STATUS_OK);

    std::shared_ptr<MtkAudio> mtkAudio = ndk::SharedRefBase::make<MtkAudio>();
    const std::string instance = std::string() + MtkAudio::descriptor + "/default";
    const binder_status_t mtkAudio_status =
            AServiceManager_addService(mtkAudio->asBinder().get(), instance.c_str());
    CHECK_EQ(mtkAudio_status, STATUS_OK);

    joinRpcThreadpool();
    return 0;
}
