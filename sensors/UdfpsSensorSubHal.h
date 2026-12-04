/*
 * Copyright (C) 2026 The LineageOS Project
 *
 * SPDX-License-Identifier: Apache-2.0
 */

#pragma once

#include <V2_0/SubHal.h>
#include <unistd.h>

#include <atomic>
#include <cstdint>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <utility>

namespace android {
namespace hardware {
namespace sensors {
namespace V2_0 {
namespace subhal {
namespace implementation {

using ::android::sp;
using ::android::hardware::Return;
using ::android::hardware::Void;
using ::android::hardware::hidl_handle;
using ::android::hardware::hidl_string;
using ::android::hardware::hidl_vec;
using ::android::hardware::sensors::V1_0::Event;
using ::android::hardware::sensors::V1_0::OperationMode;
using ::android::hardware::sensors::V1_0::RateLevel;
using ::android::hardware::sensors::V1_0::Result;
using ::android::hardware::sensors::V1_0::SensorInfo;
using ::android::hardware::sensors::V1_0::SharedMemInfo;
using ::android::hardware::sensors::V2_0::implementation::IHalProxyCallback;
using ::android::hardware::sensors::V2_0::implementation::ISensorsSubHal;

class UdfpsSensorSubHal : public ISensorsSubHal {
  public:
    UdfpsSensorSubHal();
    ~UdfpsSensorSubHal() override;
    UdfpsSensorSubHal(const UdfpsSensorSubHal&) = delete;
    UdfpsSensorSubHal& operator=(const UdfpsSensorSubHal&) = delete;
    UdfpsSensorSubHal(UdfpsSensorSubHal&&) = delete;
    UdfpsSensorSubHal& operator=(UdfpsSensorSubHal&&) = delete;

    Return<void> getSensorsList(getSensorsList_cb _hidl_cb) override;
    Return<Result> setOperationMode(OperationMode mode) override;
    Return<Result> activate(int32_t sensorHandle, bool enabled) override;
    Return<Result> batch(int32_t sensorHandle, int64_t samplingPeriodNs,
                         int64_t maxReportLatencyNs) override;
    Return<Result> flush(int32_t sensorHandle) override;
    Return<Result> injectSensorData(const Event& event) override;
    Return<void> registerDirectChannel(const SharedMemInfo& mem,
                                       registerDirectChannel_cb _hidl_cb) override;
    Return<Result> unregisterDirectChannel(int32_t channelHandle) override;
    Return<void> configDirectReport(int32_t sensorHandle, int32_t channelHandle, RateLevel rate,
                                    configDirectReport_cb _hidl_cb) override;

    Return<void> debug(const hidl_handle& fd, const hidl_vec<hidl_string>& args) override;
    const std::string getName() override { return "degas-udfps"; }
    Return<Result> initialize(const sp<IHalProxyCallback>& halProxyCallback) override;

  private:
    class ScopedFd {
      public:
        ScopedFd() = default;
        explicit ScopedFd(int fd) noexcept : mFd(fd) {}
        ~ScopedFd() { reset(); }

        ScopedFd(const ScopedFd&) = delete;
        ScopedFd& operator=(const ScopedFd&) = delete;

        ScopedFd(ScopedFd&& other) noexcept : mFd(std::exchange(other.mFd, -1)) {}
        ScopedFd& operator=(ScopedFd&& other) noexcept {
            if (this != &other) {
                reset(std::exchange(other.mFd, -1));
            }
            return *this;
        }

        int get() const noexcept { return mFd; }
        bool valid() const noexcept { return mFd >= 0; }

        void reset(int newFd = -1) noexcept {
            if (mFd >= 0) {
                close(mFd);
            }
            mFd = newFd;
        }

      private:
        int mFd{-1};
    };

    struct ReaderState {
        std::atomic<bool> stop{false};
    };

    static ScopedFd tryOpenTouchEventNode(const std::string& path);
    static ScopedFd openTouchDevice();

    bool startReaderLocked();
    void stopReaderLocked();
    void disarmAndStopReaderLocked();

    void readerLoop(ScopedFd inputFd, int wakeupFd, std::shared_ptr<ReaderState> state);
    bool postWakeupEvent(const Event& event);
    void reportPress();
    void reportDoubleTap();

    SensorInfo mSensorInfo{};
    SensorInfo mDoubleTapSensorInfo{};

    std::mutex mThreadMutex;
    ScopedFd mWakeupFd;
    std::shared_ptr<ReaderState> mReaderState;
    std::thread mThread;

    std::mutex mArmedMutex;
    bool mArmed{false};
    bool mDoubleTapArmed{false};
    bool mReaderAlive{false};
    std::atomic<uint32_t> mDoubleTapResetGen{0};

    std::mutex mCallbackMutex;
    sp<IHalProxyCallback> mCallback;
};

}  // namespace implementation
}  // namespace subhal
}  // namespace V2_0
}  // namespace sensors
}  // namespace hardware
}  // namespace android
