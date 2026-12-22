/*
 * Copyright (C) 2026 The LineageOS Project
 *
 * SPDX-License-Identifier: Apache-2.0
 */

#define LOG_TAG "degas-udfps-subhal"

#include "UdfpsSensorSubHal.h"

#include <dirent.h>
#include <fcntl.h>
#include <linux/input.h>
#include <log/log.h>
#include <poll.h>
#include <sys/eventfd.h>
#include <sys/ioctl.h>
#include <unistd.h>
#include <utils/SystemClock.h>

#include <cerrno>
#include <cinttypes>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <utility>
#include <vector>

namespace android {
namespace hardware {
namespace sensors {
namespace V2_0 {
namespace subhal {
namespace implementation {
using ::android::hardware::sensors::V1_0::SensorFlagBits;
using ::android::hardware::sensors::V1_0::SensorType;

namespace {
constexpr int32_t kUdfpsHandle = 1;
constexpr int32_t kDoubleTapHandle = 2;
constexpr int32_t kSingleTapHandle = 3;

constexpr uint16_t kFodKeyCode = 0x152;
constexpr uint16_t kSingleTapKeyCode = 0x162;
constexpr int kMaxSlots = 16;

constexpr int64_t kMinTapDurationMs = 10;
constexpr int64_t kMaxTapDurationMs = 260;
constexpr int64_t kMaxSingleTapDurationMs = 400;
constexpr int64_t kMinTapGapMs = 20;
constexpr int64_t kMaxDoubleTapWindowMs = 500;
constexpr int64_t kFodTapSuppressNs = 150LL * 1000LL * 1000LL;

constexpr const char* kTouchDeviceNames[] = {"goodix_ts", "focaltech_ts"};
constexpr char kInputDir[] = "/dev/input";

constexpr float kPanelWidth = 1220.0f;
constexpr float kPanelHeight = 2712.0f;

constexpr float kFodCentreX = 610.0f;
constexpr float kFodCentreY = 2444.0f;
constexpr float kFodMajor = 105.0f;
constexpr float kFodMinor = 105.0f;

bool isTouchDevice(const char* name) {
    for (const char* candidate : kTouchDeviceNames) {
        if (strcmp(name, candidate) == 0) {
            return true;
        }
    }
    return false;
}

void signalWakeupFd(int fd) {
    if (fd < 0) {
        return;
    }
    const uint64_t wake = 1;
    ssize_t written;
    do {
        written = write(fd, &wake, sizeof(wake));
    } while (written < 0 && errno == EINTR);
    if (written < 0 && errno != EAGAIN) {
        ALOGW("failed to signal wakeup eventfd: %s", strerror(errno));
    }
}

}  // namespace

UdfpsSensorSubHal::UdfpsSensorSubHal() {
    mSensorInfo.sensorHandle = kUdfpsHandle;
    mSensorInfo.name = "UDFPS Long Press";
    mSensorInfo.vendor = "Xiaomi";
    mSensorInfo.version = 1;
    mSensorInfo.type =
            static_cast<SensorType>(static_cast<int32_t>(SensorType::DEVICE_PRIVATE_BASE) + 1);
    mSensorInfo.typeAsString = "org.degas.sensor.udfps_long_press";
    mSensorInfo.maxRange = 4096.0f;
    mSensorInfo.resolution = 1.0f;
    mSensorInfo.power = 0.0f;
    mSensorInfo.minDelay = -1;
    mSensorInfo.maxDelay = 0;
    mSensorInfo.fifoReservedEventCount = 0;
    mSensorInfo.fifoMaxEventCount = 0;
    mSensorInfo.requiredPermission = "";
    mSensorInfo.flags = static_cast<uint32_t>(SensorFlagBits::ONE_SHOT_MODE) |
                        static_cast<uint32_t>(SensorFlagBits::WAKE_UP);

    mDoubleTapSensorInfo.sensorHandle = kDoubleTapHandle;
    mDoubleTapSensorInfo.name = "AOD Double Tap";
    mDoubleTapSensorInfo.vendor = "Xiaomi";
    mDoubleTapSensorInfo.version = 1;
    mDoubleTapSensorInfo.type =
            static_cast<SensorType>(static_cast<int32_t>(SensorType::DEVICE_PRIVATE_BASE) + 2);
    mDoubleTapSensorInfo.typeAsString = "org.degas.sensor.double_tap";
    mDoubleTapSensorInfo.maxRange = 1.0f;
    mDoubleTapSensorInfo.resolution = 1.0f;
    mDoubleTapSensorInfo.power = 0.0f;
    mDoubleTapSensorInfo.minDelay = -1;
    mDoubleTapSensorInfo.maxDelay = 0;
    mDoubleTapSensorInfo.fifoReservedEventCount = 0;
    mDoubleTapSensorInfo.fifoMaxEventCount = 0;
    mDoubleTapSensorInfo.requiredPermission = "";
    mDoubleTapSensorInfo.flags = static_cast<uint32_t>(SensorFlagBits::ONE_SHOT_MODE) |
                                 static_cast<uint32_t>(SensorFlagBits::WAKE_UP);

    mSingleTapSensorInfo = mDoubleTapSensorInfo;
    mSingleTapSensorInfo.sensorHandle = kSingleTapHandle;
    mSingleTapSensorInfo.name = "AOD Single Tap";
    mSingleTapSensorInfo.type =
            static_cast<SensorType>(static_cast<int32_t>(SensorType::DEVICE_PRIVATE_BASE) + 3);
    mSingleTapSensorInfo.typeAsString = "org.degas.sensor.single_tap";
    mSingleTapSensorInfo.maxRange = 4096.0f;
}

UdfpsSensorSubHal::~UdfpsSensorSubHal() {
    std::lock_guard<std::mutex> threadLock(mThreadMutex);
    {
        std::lock_guard<std::mutex> armedLock(mArmedMutex);
        mArmed = false;
        mDoubleTapArmed = false;
        mSingleTapArmed = false;
    }
    stopReaderLocked();
}

Return<Result> UdfpsSensorSubHal::initialize(const sp<IHalProxyCallback>& halProxyCallback) {
    {
        std::lock_guard<std::mutex> threadLock(mThreadMutex);
        {
            std::lock_guard<std::mutex> armedLock(mArmedMutex);
            mArmed = false;
            mDoubleTapArmed = false;
            mSingleTapArmed = false;
        }
        stopReaderLocked();
    }

    std::lock_guard<std::mutex> lock(mCallbackMutex);
    mCallback = halProxyCallback;
    return Result::OK;
}

Return<void> UdfpsSensorSubHal::getSensorsList(getSensorsList_cb _hidl_cb) {
    hidl_vec<SensorInfo> sensors{mSensorInfo, mDoubleTapSensorInfo, mSingleTapSensorInfo};
    _hidl_cb(sensors);
    return Void();
}

Return<Result> UdfpsSensorSubHal::setOperationMode(OperationMode mode) {
    return mode == OperationMode::NORMAL ? Result::OK : Result::BAD_VALUE;
}

Return<Result> UdfpsSensorSubHal::activate(int32_t sensorHandle, bool enabled) {
    if (sensorHandle != kUdfpsHandle && sensorHandle != kDoubleTapHandle &&
        sensorHandle != kSingleTapHandle) {
        return Result::BAD_VALUE;
    }

    std::lock_guard<std::mutex> threadLock(mThreadMutex);

    bool needReader = false;
    {
        std::lock_guard<std::mutex> armedLock(mArmedMutex);
        if (sensorHandle == kUdfpsHandle) {
            mArmed = enabled;
        } else {
            (sensorHandle == kDoubleTapHandle ? mDoubleTapArmed : mSingleTapArmed) = enabled;
            if (enabled) {
                mTapResetGen.fetch_add(1, std::memory_order_release);
            }
        }
        needReader = anyArmedLocked();
    }

    if (needReader) {
        if (!startReaderLocked()) {
            std::lock_guard<std::mutex> armedLock(mArmedMutex);
            mArmed = false;
            mDoubleTapArmed = false;
            mSingleTapArmed = false;
            return Result::INVALID_OPERATION;
        }
    } else {
        stopReaderLocked();
    }

    return Result::OK;
}

Return<Result> UdfpsSensorSubHal::batch(int32_t sensorHandle, int64_t /*samplingPeriodNs*/,
                                        int64_t /*maxReportLatencyNs*/) {
    return (sensorHandle == kUdfpsHandle || sensorHandle == kDoubleTapHandle ||
            sensorHandle == kSingleTapHandle)
                   ? Result::OK
                   : Result::BAD_VALUE;
}

Return<Result> UdfpsSensorSubHal::flush(int32_t /*sensorHandle*/) {
    return Result::BAD_VALUE;
}

Return<Result> UdfpsSensorSubHal::injectSensorData(const Event& /*event*/) {
    return Result::INVALID_OPERATION;
}

Return<void> UdfpsSensorSubHal::registerDirectChannel(const SharedMemInfo& /*mem*/,
                                                      registerDirectChannel_cb _hidl_cb) {
    _hidl_cb(Result::INVALID_OPERATION, -1);
    return Void();
}

Return<Result> UdfpsSensorSubHal::unregisterDirectChannel(int32_t /*channelHandle*/) {
    return Result::INVALID_OPERATION;
}

Return<void> UdfpsSensorSubHal::configDirectReport(int32_t /*sensorHandle*/,
                                                   int32_t /*channelHandle*/,
                                                   RateLevel /*rate*/,
                                                   configDirectReport_cb _hidl_cb) {
    _hidl_cb(Result::INVALID_OPERATION, -1);
    return Void();
}

Return<void> UdfpsSensorSubHal::debug(const hidl_handle& fd,
                                      const hidl_vec<hidl_string>& /*args*/) {
    if (fd == nullptr || fd->numFds < 1) {
        return Void();
    }

    bool armed = false;
    bool doubleTapArmed = false;
    bool singleTapArmed = false;
    bool reading = false;
    {
        std::lock_guard<std::mutex> lock(mArmedMutex);
        armed = mArmed;
        doubleTapArmed = mDoubleTapArmed;
        singleTapArmed = mSingleTapArmed;
        reading = mReaderAlive;
    }
    dprintf(fd->data[0],
            "degas touch subhal: udfps_armed=%d, double_tap_armed=%d, single_tap_armed=%d, "
            "reading_input=%d\n",
            armed ? 1 : 0, doubleTapArmed ? 1 : 0, singleTapArmed ? 1 : 0, reading ? 1 : 0);
    return Void();
}

int UdfpsSensorSubHal::openTouchDevice() {
    DIR* dir = opendir(kInputDir);
    if (dir == nullptr) {
        ALOGE("failed to open %s: %s", kInputDir, strerror(errno));
        return -1;
    }

    int found = -1;
    dirent* entry;
    while ((entry = readdir(dir)) != nullptr) {
        if (strncmp(entry->d_name, "event", 5) != 0) {
            continue;
        }
        const std::string path = std::string(kInputDir) + "/" + entry->d_name;
        int fd = open(path.c_str(), O_RDONLY | O_NONBLOCK | O_CLOEXEC);
        if (fd < 0) {
            continue;
        }
        char name[128] = {};
        if (ioctl(fd, EVIOCGNAME(sizeof(name) - 1), name) >= 0 && isTouchDevice(name)) {
            ALOGI("watching %s (%s)", path.c_str(), name);
            found = fd;
            break;
        }
        close(fd);
    }
    closedir(dir);

    if (found < 0) {
        ALOGE("no goodix_ts or focaltech_ts input device");
    }
    return found;
}

bool UdfpsSensorSubHal::startReaderLocked() {
    if (mThread.joinable()) {
        bool alive = false;
        {
            std::lock_guard<std::mutex> armedLock(mArmedMutex);
            alive = mReaderAlive;
        }
        if (alive) {
            return true;
        }
        stopReaderLocked();
    }

    int inputFd = openTouchDevice();
    if (inputFd < 0) {
        return false;
    }

    int wakeupFd = eventfd(0, EFD_NONBLOCK | EFD_CLOEXEC);
    if (wakeupFd < 0) {
        ALOGE("failed to create wakeup eventfd: %s", strerror(errno));
        close(inputFd);
        return false;
    }

    auto state = std::make_shared<ReaderState>();
    mWakeupFd = wakeupFd;
    mReaderState = state;
    {
        std::lock_guard<std::mutex> armedLock(mArmedMutex);
        mReaderAlive = true;
    }
    mThread = std::thread(&UdfpsSensorSubHal::readerLoop, this, inputFd, wakeupFd,
                          std::move(state));
    return true;
}

void UdfpsSensorSubHal::stopReaderLocked() {
    if (!mThread.joinable()) {
        if (mWakeupFd >= 0) {
            close(mWakeupFd);
            mWakeupFd = -1;
        }
        mReaderState.reset();
        std::lock_guard<std::mutex> armedLock(mArmedMutex);
        mReaderAlive = false;
        return;
    }

    if (mReaderState != nullptr) {
        mReaderState->stop.store(true, std::memory_order_release);
    }
    signalWakeupFd(mWakeupFd);

    mThread.join();
    if (mWakeupFd >= 0) {
        close(mWakeupFd);
        mWakeupFd = -1;
    }
    mReaderState.reset();

    std::lock_guard<std::mutex> armedLock(mArmedMutex);
    mReaderAlive = false;
}

void UdfpsSensorSubHal::readerLoop(int inputFd, int wakeupFd, std::shared_ptr<ReaderState> state) {
    input_absinfo absX{};
    int32_t maxX = 121999;
    if (ioctl(inputFd, EVIOCGABS(ABS_MT_POSITION_X), &absX) >= 0 && absX.maximum > 0) {
        maxX = absX.maximum;
    }
    input_absinfo absY{};
    int32_t maxY = 271199;
    if (ioctl(inputFd, EVIOCGABS(ABS_MT_POSITION_Y), &absY) >= 0 && absY.maximum > 0) {
        maxY = absY.maximum;
    }
    const int64_t tapMoveSlop = static_cast<int64_t>(maxX) * 8 / 100;
    const int64_t doubleTapSlop = static_cast<int64_t>(maxX) * 16 / 100;

    int32_t slotTrackingId[kMaxSlots];
    int32_t slotX[kMaxSlots] = {};
    int32_t slotY[kMaxSlots] = {};
    int currentSlot = 0;
    bool sawTrackingId = false;
    bool btnTouch = false;

    bool wasTouching = false;
    bool hadMultiTouch = false;
    bool hadFod = false;
    bool frameHadFod = false;
    bool fodKeyDown = false;
    int64_t lastFodPressNs = 0;
    int64_t downTimeNs = 0;
    int32_t downX = 0;
    int32_t downY = 0;
    int32_t lastX = 0;
    int32_t lastY = 0;

    bool hasFirstTap = false;
    int64_t firstTapDownNs = 0;
    int64_t firstTapUpNs = 0;
    int32_t firstTapX = 0;
    int32_t firstTapY = 0;

    auto resetTouchState = [&]() {
        for (int s = 0; s < kMaxSlots; s++) {
            slotTrackingId[s] = -1;
            slotX[s] = 0;
            slotY[s] = 0;
        }
        currentSlot = 0;
        sawTrackingId = false;
        btnTouch = false;
        wasTouching = false;
        hadMultiTouch = false;
        hadFod = false;
        frameHadFod = false;
        fodKeyDown = false;
        hasFirstTap = false;
    };
    resetTouchState();

    uint32_t seenResetGen = mTapResetGen.load(std::memory_order_acquire);

    auto shouldExitDisarmed = [&]() -> bool {
        std::lock_guard<std::mutex> armedLock(mArmedMutex);
        if (!anyArmedLocked()) {
            mReaderAlive = false;
            return true;
        }
        return false;
    };

    pollfd pfds[2] = {
            {.fd = inputFd, .events = POLLIN, .revents = 0},
            {.fd = wakeupFd, .events = POLLIN, .revents = 0},
    };

    while (!state->stop.load(std::memory_order_acquire)) {
        if (shouldExitDisarmed()) {
            break;
        }

        pfds[0].revents = 0;
        pfds[1].revents = 0;
        const int ret = poll(pfds, 2, -1);
        if (ret < 0) {
            if (errno == EINTR) {
                continue;
            }
            ALOGE("poll failed: %s", strerror(errno));
            break;
        }
        if (state->stop.load(std::memory_order_acquire) ||
            (pfds[1].revents & (POLLIN | POLLERR | POLLHUP | POLLNVAL))) {
            break;
        }
        if (pfds[0].revents & (POLLERR | POLLHUP | POLLNVAL)) {
            ALOGE("input fd error state: revents=0x%x",
                  static_cast<unsigned int>(pfds[0].revents));
            break;
        }
        if (!(pfds[0].revents & POLLIN)) {
            continue;
        }

        input_event events[32];
        const ssize_t bytes = read(inputFd, events, sizeof(events));
        if (bytes < 0) {
            if (errno == EINTR || errno == EAGAIN) {
                continue;
            }
            ALOGE("read failed: %s", strerror(errno));
            break;
        }
        if (bytes == 0) {
            ALOGE("unexpected EOF on input fd");
            break;
        }

        const uint32_t gen = mTapResetGen.load(std::memory_order_acquire);
        if (gen != seenResetGen) {
            seenResetGen = gen;
            resetTouchState();
        }

        const size_t count = static_cast<size_t>(bytes) / sizeof(input_event);
        for (size_t i = 0; i < count; i++) {
            const auto& ev = events[i];
            if (ev.type == EV_KEY) {
                if (ev.code == kFodKeyCode) {
                    fodKeyDown = (ev.value != 0);
                    lastFodPressNs = ::android::elapsedRealtimeNano();
                    if (ev.value == 1) {
                        frameHadFod = true;
                        hadFod = true;
                        hasFirstTap = false;
                        reportPress();
                    }
                } else if (ev.code == kSingleTapKeyCode && ev.value == 1) {
                    const bool onFod = fodKeyDown || frameHadFod ||
                                       (lastFodPressNs > 0 &&
                                        (::android::elapsedRealtimeNano() - lastFodPressNs) <
                                                kFodTapSuppressNs);
                    if (!onFod) {
                        reportSingleTap(0.0f, 0.0f);
                    }
                } else if (ev.code == BTN_TOUCH) {
                    btnTouch = (ev.value != 0);
                }
            } else if (ev.type == EV_ABS) {
                switch (ev.code) {
                    case ABS_MT_SLOT:
                        if (ev.value >= 0 && ev.value < kMaxSlots) {
                            currentSlot = ev.value;
                        }
                        break;
                    case ABS_MT_TRACKING_ID:
                        sawTrackingId = true;
                        slotTrackingId[currentSlot] = ev.value;
                        break;
                    case ABS_MT_POSITION_X:
                        slotX[currentSlot] = ev.value;
                        break;
                    case ABS_MT_POSITION_Y:
                        slotY[currentSlot] = ev.value;
                        break;
                    default:
                        break;
                }
            } else if (ev.type == EV_SYN && ev.code == SYN_DROPPED) {
                ALOGW("input SYN_DROPPED: resetting touch slot state");
                resetTouchState();
            } else if (ev.type == EV_SYN && ev.code == SYN_REPORT) {
                int activeCount = 0;
                int primarySlot = 0;
                if (sawTrackingId) {
                    for (int s = 0; s < kMaxSlots; s++) {
                        if (slotTrackingId[s] >= 0) {
                            if (activeCount == 0) {
                                primarySlot = s;
                            }
                            activeCount++;
                        }
                    }
                } else if (btnTouch) {
                    activeCount = 1;
                    primarySlot = 0;
                }

                const bool nowTouching = activeCount > 0;
                const int32_t curX = slotX[primarySlot];
                const int32_t curY = slotY[primarySlot];

                if (!wasTouching && nowTouching) {
                    downTimeNs = ::android::elapsedRealtimeNano();
                    downX = curX;
                    downY = curY;
                    lastX = curX;
                    lastY = curY;
                    hadMultiTouch = (activeCount > 1);
                    hadFod = frameHadFod || fodKeyDown ||
                             (lastFodPressNs > 0 &&
                              (downTimeNs - lastFodPressNs) < kFodTapSuppressNs);
                } else if (wasTouching && nowTouching) {
                    lastX = curX;
                    lastY = curY;
                    if (activeCount > 1) {
                        hadMultiTouch = true;
                    }
                    if (frameHadFod || fodKeyDown) {
                        hadFod = true;
                    }
                } else if (wasTouching && !nowTouching) {
                    const int64_t upTimeNs = ::android::elapsedRealtimeNano();
                    const int64_t durationMs = (upTimeNs - downTimeNs) / 1000000LL;
                    const int64_t dx = std::llabs(static_cast<int64_t>(lastX) - downX);
                    const int64_t dy = std::llabs(static_cast<int64_t>(lastY) - downY);

                    bool doubleTapArmed = false;
                    bool singleTapArmed = false;
                    {
                        std::lock_guard<std::mutex> armedLock(mArmedMutex);
                        doubleTapArmed = mDoubleTapArmed;
                        singleTapArmed = mSingleTapArmed;
                    }

                    const bool touchedFod = hadFod || frameHadFod || fodKeyDown;
                    const bool stayedPut = !hadMultiTouch && !touchedFod && dx <= tapMoveSlop &&
                                           dy <= tapMoveSlop;
                    if (stayedPut && durationMs <= kMaxSingleTapDurationMs) {
                        reportSingleTap(downX * kPanelWidth / (maxX + 1.0f),
                                        downY * kPanelHeight / (maxY + 1.0f));
                    } else if (singleTapArmed) {
                        ALOGI("not a single tap: %" PRId64 " ms, moved %" PRId64 ",%" PRId64
                              " of %" PRId64 ", multi=%d, fod=%d",
                              durationMs, dx, dy, tapMoveSlop, hadMultiTouch, touchedFod);
                    }
                    const bool isCleanTap = stayedPut && durationMs >= kMinTapDurationMs &&
                                            durationMs <= kMaxTapDurationMs;
                    if (isCleanTap && doubleTapArmed) {
                        if (hasFirstTap) {
                            const int64_t gapMs = (downTimeNs - firstTapUpNs) / 1000000LL;
                            const int64_t totalMs = (upTimeNs - firstTapDownNs) / 1000000LL;
                            const int64_t ddx =
                                    std::llabs(static_cast<int64_t>(downX) - firstTapX);
                            const int64_t ddy =
                                    std::llabs(static_cast<int64_t>(downY) - firstTapY);
                            if (gapMs >= kMinTapGapMs && totalMs <= kMaxDoubleTapWindowMs &&
                                ddx <= doubleTapSlop && ddy <= doubleTapSlop) {
                                hasFirstTap = false;
                                reportDoubleTap();
                            } else {
                                firstTapDownNs = downTimeNs;
                                firstTapUpNs = upTimeNs;
                                firstTapX = downX;
                                firstTapY = downY;
                            }
                        } else {
                            hasFirstTap = true;
                            firstTapDownNs = downTimeNs;
                            firstTapUpNs = upTimeNs;
                            firstTapX = downX;
                            firstTapY = downY;
                        }
                    } else {
                        hasFirstTap = false;
                    }
                }

                wasTouching = nowTouching;
                frameHadFod = false;
            }
        }

        if (shouldExitDisarmed()) {
            break;
        }
    }

    {
        std::lock_guard<std::mutex> armedLock(mArmedMutex);
        mReaderAlive = false;
    }
    close(inputFd);
}

void UdfpsSensorSubHal::reportPress() {
    {
        std::lock_guard<std::mutex> armedLock(mArmedMutex);
        if (!mArmed) {
            return;
        }
        mArmed = false;
    }

    sp<IHalProxyCallback> callback;
    {
        std::lock_guard<std::mutex> lock(mCallbackMutex);
        callback = mCallback;
    }
    if (callback == nullptr) {
        return;
    }

    Event event{};
    event.sensorHandle = mSensorInfo.sensorHandle;
    event.sensorType = mSensorInfo.type;
    event.timestamp = ::android::elapsedRealtimeNano();
    event.u.data[0] = kFodCentreX;
    event.u.data[1] = kFodCentreY;
    event.u.data[2] = kFodMajor;
    event.u.data[3] = kFodMinor;

    ALOGI("reporting UDFPS press at %.0f,%.0f", kFodCentreX, kFodCentreY);

    std::vector<Event> events{event};
    callback->postEvents(events, callback->createScopedWakelock(true));
}

void UdfpsSensorSubHal::reportDoubleTap() {
    {
        std::lock_guard<std::mutex> armedLock(mArmedMutex);
        if (!mDoubleTapArmed) {
            return;
        }
        mDoubleTapArmed = false;
    }

    sp<IHalProxyCallback> callback;
    {
        std::lock_guard<std::mutex> lock(mCallbackMutex);
        callback = mCallback;
    }
    if (callback == nullptr) {
        return;
    }

    Event event{};
    event.sensorHandle = mDoubleTapSensorInfo.sensorHandle;
    event.sensorType = mDoubleTapSensorInfo.type;
    event.timestamp = ::android::elapsedRealtimeNano();
    event.u.data[0] = 1.0f;

    ALOGI("reporting AOD double tap");

    std::vector<Event> events{event};
    callback->postEvents(events, callback->createScopedWakelock(true));
}

void UdfpsSensorSubHal::reportSingleTap(float x, float y) {
    {
        std::lock_guard<std::mutex> armedLock(mArmedMutex);
        if (!mSingleTapArmed) {
            return;
        }
        mSingleTapArmed = false;
    }

    sp<IHalProxyCallback> callback;
    {
        std::lock_guard<std::mutex> lock(mCallbackMutex);
        callback = mCallback;
    }
    if (callback == nullptr) {
        return;
    }

    Event event{};
    event.sensorHandle = mSingleTapSensorInfo.sensorHandle;
    event.sensorType = mSingleTapSensorInfo.type;
    event.timestamp = ::android::elapsedRealtimeNano();
    event.u.data[0] = x;
    event.u.data[1] = y;

    ALOGI("reporting AOD single tap at %.0f,%.0f", x, y);

    std::vector<Event> events{event};
    callback->postEvents(events, callback->createScopedWakelock(true));
}

}  // namespace implementation
}  // namespace subhal
}  // namespace V2_0
}  // namespace sensors
}  // namespace hardware
}  // namespace android

::android::hardware::sensors::V2_0::implementation::ISensorsSubHal* sensorsHalGetSubHal(
        uint32_t* version) {
    static ::android::hardware::sensors::V2_0::subhal::implementation::UdfpsSensorSubHal subHal;
    *version = SUB_HAL_2_0_VERSION;
    return &subHal;
}
