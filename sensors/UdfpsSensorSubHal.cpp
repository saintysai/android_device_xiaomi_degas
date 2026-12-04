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

#include <array>
#include <cerrno>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <string_view>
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
constexpr int32_t kUdfpsSensorTypeOffset = 1;
constexpr int32_t kDoubleTapSensorTypeOffset = 2;
constexpr int32_t kSensorVersion = 1;
constexpr float kUdfpsMaxRange = 4096.0f;
constexpr float kDoubleTapMaxRange = 1.0f;
constexpr float kSensorResolution = 1.0f;
constexpr float kSensorPowerMa = 0.0f;
constexpr int32_t kSensorMinDelayOneShot = -1;
constexpr int32_t kSensorMaxDelay = 0;
constexpr int32_t kInvalidChannelHandle = -1;
constexpr float kDoubleTapEventValue = 1.0f;

constexpr uint16_t kFodKeyCode = 0x152;
constexpr int kMaxSlots = 16;
constexpr int32_t kKeyPressed = 1;
constexpr int32_t kInvalidTrackingId = -1;

constexpr int32_t kDefaultMaxTouchX = 121999;
constexpr int64_t kTapMoveSlopPercent = 8;
constexpr int64_t kDoubleTapSlopPercent = 16;
constexpr int64_t kPercentDivisor = 100;

constexpr int64_t kNsPerMs = 1'000'000LL;
constexpr int64_t kMinTapDurationMs = 10;
constexpr int64_t kMaxTapDurationMs = 260;
constexpr int64_t kMinTapGapMs = 20;
constexpr int64_t kMaxDoubleTapWindowMs = 500;
constexpr int64_t kFodTapSuppressNs = 150LL * kNsPerMs;

constexpr size_t kDeviceNameBufSize = 128;
constexpr size_t kInputEventBatchSize = 32;
constexpr short kPollErrorMask = POLLERR | POLLHUP | POLLNVAL;

constexpr std::array<std::string_view, 2> kTouchDeviceNames = {"goodix_ts", "focaltech_ts"};
constexpr char kInputDir[] = "/dev/input";
constexpr std::string_view kEventNodePrefix = "event";

constexpr float kFodCentreX = 610.0f;
constexpr float kFodCentreY = 2444.0f;
constexpr float kFodMajor = 105.0f;
constexpr float kFodMinor = 105.0f;

constexpr bool isValidSensorHandle(int32_t sensorHandle) {
    return sensorHandle == kUdfpsHandle || sensorHandle == kDoubleTapHandle;
}

SensorInfo makeOneShotWakeupSensorInfo(int32_t handle, const char* name, int32_t typeOffset,
                                       const char* typeAsString, float maxRange) {
    SensorInfo info{};
    info.sensorHandle = handle;
    info.name = name;
    info.vendor = "Xiaomi";
    info.version = kSensorVersion;
    info.type = static_cast<SensorType>(static_cast<int32_t>(SensorType::DEVICE_PRIVATE_BASE) +
                                        typeOffset);
    info.typeAsString = typeAsString;
    info.maxRange = maxRange;
    info.resolution = kSensorResolution;
    info.power = kSensorPowerMa;
    info.minDelay = kSensorMinDelayOneShot;
    info.maxDelay = kSensorMaxDelay;
    info.fifoReservedEventCount = 0;
    info.fifoMaxEventCount = 0;
    info.requiredPermission = "";
    info.flags = static_cast<uint32_t>(SensorFlagBits::ONE_SHOT_MODE) |
                 static_cast<uint32_t>(SensorFlagBits::WAKE_UP);
    return info;
}

struct DirCloser {
    void operator()(DIR* dir) const noexcept {
        if (dir != nullptr) {
            closedir(dir);
        }
    }
};

using ScopedDir = std::unique_ptr<DIR, DirCloser>;

template <typename Arg>
int ioctlNoIntr(int fd, unsigned int request, Arg arg) {
    int rc;
    do {
        rc = ioctl(fd, request, arg);
    } while (rc < 0 && errno == EINTR);
    return rc;
}

bool isTouchDevice(std::string_view name) {
    for (std::string_view candidate : kTouchDeviceNames) {
        if (name == candidate) {
            return true;
        }
    }
    return false;
}

int pollNoIntr(pollfd* fds, nfds_t nfds) {
    int ret;
    do {
        ret = poll(fds, nfds, -1);
    } while (ret < 0 && errno == EINTR);
    return ret;
}

int32_t queryMaxTouchX(int inputFd) {
    input_absinfo absX{};
    if (ioctlNoIntr(inputFd, EVIOCGABS(ABS_MT_POSITION_X), &absX) >= 0 && absX.maximum > 0) {
        return absX.maximum;
    }
    return kDefaultMaxTouchX;
}

enum class TouchAction {
    None,
    FodPress,
    DoubleTap,
};

struct TouchTapState {
    int64_t tapMoveSlop{0};
    int64_t doubleTapSlop{0};

    std::array<int32_t, kMaxSlots> slotTrackingId{};
    std::array<int32_t, kMaxSlots> slotX{};
    std::array<int32_t, kMaxSlots> slotY{};
    int currentSlot{0};
    bool sawTrackingId{false};
    bool btnTouch{false};

    bool wasTouching{false};
    bool hadMultiTouch{false};
    bool hadFod{false};
    bool frameHadFod{false};
    bool fodKeyDown{false};
    int64_t lastFodPressNs{0};
    int64_t downTimeNs{0};
    int32_t downX{0};
    int32_t downY{0};
    int32_t lastX{0};
    int32_t lastY{0};

    bool hasFirstTap{false};
    int64_t firstTapDownNs{0};
    int64_t firstTapUpNs{0};
    int32_t firstTapX{0};
    int32_t firstTapY{0};

    explicit TouchTapState(int32_t maxX)
        : tapMoveSlop(static_cast<int64_t>(maxX) * kTapMoveSlopPercent / kPercentDivisor),
          doubleTapSlop(static_cast<int64_t>(maxX) * kDoubleTapSlopPercent / kPercentDivisor) {
        reset();
    }

    void reset() {
        slotTrackingId.fill(kInvalidTrackingId);
        slotX.fill(0);
        slotY.fill(0);
        currentSlot = 0;
        sawTrackingId = false;
        btnTouch = false;
        wasTouching = false;
        hadMultiTouch = false;
        hadFod = false;
        frameHadFod = false;
        fodKeyDown = false;
        hasFirstTap = false;
    }

    template <typename IsDoubleTapArmedFn>
    TouchAction processEvent(const input_event& ev, IsDoubleTapArmedFn&& isDoubleTapArmed) {
        if (ev.type == EV_KEY) {
            return handleKeyEvent(ev);
        }
        if (ev.type == EV_ABS) {
            handleAbsEvent(ev);
            return TouchAction::None;
        }
        if (ev.type == EV_SYN && ev.code == SYN_DROPPED) {
            ALOGW("input SYN_DROPPED: resetting touch slot state");
            reset();
            return TouchAction::None;
        }
        if (ev.type == EV_SYN && ev.code == SYN_REPORT) {
            return handleSynReport(std::forward<IsDoubleTapArmedFn>(isDoubleTapArmed));
        }
        return TouchAction::None;
    }

  private:
    TouchAction handleKeyEvent(const input_event& ev) {
        if (ev.code == kFodKeyCode) {
            fodKeyDown = (ev.value != 0);
            lastFodPressNs = ::android::elapsedRealtimeNano();
            if (ev.value == kKeyPressed) {
                frameHadFod = true;
                hadFod = true;
                hasFirstTap = false;
                return TouchAction::FodPress;
            }
        } else if (ev.code == BTN_TOUCH) {
            btnTouch = (ev.value != 0);
        }
        return TouchAction::None;
    }

    void handleAbsEvent(const input_event& ev) {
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
    }

    void recordFirstTap(int64_t upTimeNs) {
        hasFirstTap = true;
        firstTapDownNs = downTimeNs;
        firstTapUpNs = upTimeNs;
        firstTapX = downX;
        firstTapY = downY;
    }

    template <typename IsDoubleTapArmedFn>
    TouchAction handleSynReport(IsDoubleTapArmedFn&& isDoubleTapArmed) {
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
        TouchAction action = TouchAction::None;

        if (!wasTouching && nowTouching) {
            downTimeNs = ::android::elapsedRealtimeNano();
            downX = curX;
            downY = curY;
            lastX = curX;
            lastY = curY;
            hadMultiTouch = (activeCount > 1);
            hadFod = frameHadFod || fodKeyDown ||
                     (lastFodPressNs > 0 && (downTimeNs - lastFodPressNs) < kFodTapSuppressNs);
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
            const int64_t durationMs = (upTimeNs - downTimeNs) / kNsPerMs;
            const int64_t dx = std::llabs(static_cast<int64_t>(lastX) - downX);
            const int64_t dy = std::llabs(static_cast<int64_t>(lastY) - downY);

            const bool isCleanTap = !hadMultiTouch && !hadFod && !frameHadFod && !fodKeyDown &&
                                    durationMs >= kMinTapDurationMs &&
                                    durationMs <= kMaxTapDurationMs && dx <= tapMoveSlop &&
                                    dy <= tapMoveSlop;
            if (isCleanTap && isDoubleTapArmed()) {
                if (hasFirstTap) {
                    const int64_t gapMs = (downTimeNs - firstTapUpNs) / kNsPerMs;
                    const int64_t totalMs = (upTimeNs - firstTapDownNs) / kNsPerMs;
                    const int64_t ddx = std::llabs(static_cast<int64_t>(downX) - firstTapX);
                    const int64_t ddy = std::llabs(static_cast<int64_t>(downY) - firstTapY);
                    if (gapMs >= kMinTapGapMs && totalMs <= kMaxDoubleTapWindowMs &&
                        ddx <= doubleTapSlop && ddy <= doubleTapSlop) {
                        hasFirstTap = false;
                        action = TouchAction::DoubleTap;
                    } else {
                        recordFirstTap(upTimeNs);
                    }
                } else {
                    recordFirstTap(upTimeNs);
                }
            } else {
                hasFirstTap = false;
            }
        }

        wasTouching = nowTouching;
        frameHadFod = false;
        return action;
    }
};

void signalWakeupFd(int fd) {
    if (fd < 0) {
        return;
    }
    const uint64_t wake = 1;
    ssize_t written;
    do {
        written = write(fd, &wake, sizeof(wake));
    } while (written < 0 && errno == EINTR);
    if (written < 0) {
        if (errno != EAGAIN) {
            ALOGW("failed to signal wakeup eventfd: %s", strerror(errno));
        }
    } else if (written != static_cast<ssize_t>(sizeof(wake))) {
        ALOGW("short write to wakeup eventfd: %zd", written);
    }
}

}  // namespace

UdfpsSensorSubHal::UdfpsSensorSubHal()
    : mSensorInfo(makeOneShotWakeupSensorInfo(kUdfpsHandle, "UDFPS Long Press",
                                              kUdfpsSensorTypeOffset,
                                              "org.degas.sensor.udfps_long_press",
                                              kUdfpsMaxRange)),
      mDoubleTapSensorInfo(makeOneShotWakeupSensorInfo(kDoubleTapHandle, "AOD Double Tap",
                                                       kDoubleTapSensorTypeOffset,
                                                       "org.degas.sensor.double_tap",
                                                       kDoubleTapMaxRange)) {}

UdfpsSensorSubHal::~UdfpsSensorSubHal() {
    std::lock_guard<std::mutex> threadLock(mThreadMutex);
    disarmAndStopReaderLocked();
}

Return<Result> UdfpsSensorSubHal::initialize(const sp<IHalProxyCallback>& halProxyCallback) {
    {
        std::lock_guard<std::mutex> threadLock(mThreadMutex);
        disarmAndStopReaderLocked();
    }

    std::lock_guard<std::mutex> lock(mCallbackMutex);
    mCallback = halProxyCallback;
    return Result::OK;
}

Return<void> UdfpsSensorSubHal::getSensorsList(getSensorsList_cb _hidl_cb) {
    hidl_vec<SensorInfo> sensors{mSensorInfo, mDoubleTapSensorInfo};
    _hidl_cb(sensors);
    return Void();
}

Return<Result> UdfpsSensorSubHal::setOperationMode(OperationMode mode) {
    return mode == OperationMode::NORMAL ? Result::OK : Result::BAD_VALUE;
}

Return<Result> UdfpsSensorSubHal::activate(int32_t sensorHandle, bool enabled) {
    if (!isValidSensorHandle(sensorHandle)) {
        return Result::BAD_VALUE;
    }

    std::lock_guard<std::mutex> threadLock(mThreadMutex);

    bool needReader = false;
    {
        std::lock_guard<std::mutex> armedLock(mArmedMutex);
        if (sensorHandle == kUdfpsHandle) {
            mArmed = enabled;
        } else {
            mDoubleTapArmed = enabled;
            if (enabled) {
                mDoubleTapResetGen.fetch_add(1, std::memory_order_release);
            }
        }
        needReader = mArmed || mDoubleTapArmed;
    }

    if (needReader) {
        if (!startReaderLocked()) {
            std::lock_guard<std::mutex> armedLock(mArmedMutex);
            mArmed = false;
            mDoubleTapArmed = false;
            return Result::INVALID_OPERATION;
        }
    } else {
        stopReaderLocked();
    }

    return Result::OK;
}

Return<Result> UdfpsSensorSubHal::batch(int32_t sensorHandle, int64_t,
                                        int64_t) {
    return isValidSensorHandle(sensorHandle) ? Result::OK : Result::BAD_VALUE;
}

Return<Result> UdfpsSensorSubHal::flush(int32_t) {
    return Result::BAD_VALUE;
}

Return<Result> UdfpsSensorSubHal::injectSensorData(const Event&) {
    return Result::INVALID_OPERATION;
}

Return<void> UdfpsSensorSubHal::registerDirectChannel(const SharedMemInfo&,
                                                      registerDirectChannel_cb _hidl_cb) {
    _hidl_cb(Result::INVALID_OPERATION, kInvalidChannelHandle);
    return Void();
}

Return<Result> UdfpsSensorSubHal::unregisterDirectChannel(int32_t) {
    return Result::INVALID_OPERATION;
}

Return<void> UdfpsSensorSubHal::configDirectReport(int32_t,
                                                   int32_t,
                                                   RateLevel,
                                                   configDirectReport_cb _hidl_cb) {
    _hidl_cb(Result::INVALID_OPERATION, kInvalidChannelHandle);
    return Void();
}

Return<void> UdfpsSensorSubHal::debug(const hidl_handle& fd,
                                      const hidl_vec<hidl_string>&) {
    if (fd == nullptr || fd->numFds < 1) {
        return Void();
    }

    bool armed = false;
    bool doubleTapArmed = false;
    bool reading = false;
    {
        std::lock_guard<std::mutex> lock(mArmedMutex);
        armed = mArmed;
        doubleTapArmed = mDoubleTapArmed;
        reading = mReaderAlive;
    }
    dprintf(fd->data[0],
            "degas touch subhal: udfps_armed=%d, double_tap_armed=%d, reading_input=%d\n",
            armed ? 1 : 0, doubleTapArmed ? 1 : 0, reading ? 1 : 0);
    return Void();
}

UdfpsSensorSubHal::ScopedFd UdfpsSensorSubHal::tryOpenTouchEventNode(const std::string& path) {
    ScopedFd fd(open(path.c_str(), O_RDONLY | O_NONBLOCK | O_CLOEXEC));
    if (!fd.valid()) {
        return {};
    }
    std::array<char, kDeviceNameBufSize> name{};
    if (ioctlNoIntr(fd.get(), EVIOCGNAME(name.size() - 1), name.data()) >= 0 &&
        isTouchDevice(name.data())) {
        ALOGI("watching %s (%s)", path.c_str(), name.data());
        return fd;
    }
    return {};
}

UdfpsSensorSubHal::ScopedFd UdfpsSensorSubHal::openTouchDevice() {
    ScopedDir dir(opendir(kInputDir));
    if (dir == nullptr) {
        ALOGE("failed to open %s: %s", kInputDir, strerror(errno));
        return {};
    }

    dirent* entry = nullptr;
    while ((entry = readdir(dir.get())) != nullptr) {
        if (!std::string_view(entry->d_name).starts_with(kEventNodePrefix)) {
            continue;
        }
        const std::string path = std::string(kInputDir) + "/" + entry->d_name;
        ScopedFd fd = tryOpenTouchEventNode(path);
        if (fd.valid()) {
            return fd;
        }
    }

    ALOGE("no goodix_ts or focaltech_ts input device");
    return {};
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

    ScopedFd inputFd = openTouchDevice();
    if (!inputFd.valid()) {
        return false;
    }

    ScopedFd wakeupFd(eventfd(0, EFD_NONBLOCK | EFD_CLOEXEC));
    if (!wakeupFd.valid()) {
        ALOGE("failed to create wakeup eventfd: %s", strerror(errno));
        return false;
    }

    const int wakeupFdRaw = wakeupFd.get();
    auto state = std::make_shared<ReaderState>();
    mWakeupFd = std::move(wakeupFd);
    mReaderState = state;
    {
        std::lock_guard<std::mutex> armedLock(mArmedMutex);
        mReaderAlive = true;
    }
    mThread = std::thread(&UdfpsSensorSubHal::readerLoop, this, std::move(inputFd), wakeupFdRaw,
                          std::move(state));
    return true;
}

void UdfpsSensorSubHal::stopReaderLocked() {
    if (!mThread.joinable()) {
        mWakeupFd.reset();
        mReaderState.reset();
        std::lock_guard<std::mutex> armedLock(mArmedMutex);
        mReaderAlive = false;
        return;
    }

    if (mReaderState != nullptr) {
        mReaderState->stop.store(true, std::memory_order_release);
    }
    signalWakeupFd(mWakeupFd.get());

    mThread.join();
    mWakeupFd.reset();
    mReaderState.reset();

    std::lock_guard<std::mutex> armedLock(mArmedMutex);
    mReaderAlive = false;
}

void UdfpsSensorSubHal::disarmAndStopReaderLocked() {
    {
        std::lock_guard<std::mutex> armedLock(mArmedMutex);
        mArmed = false;
        mDoubleTapArmed = false;
    }
    stopReaderLocked();
}

void UdfpsSensorSubHal::readerLoop(ScopedFd inputFd, int wakeupFd,
                                   std::shared_ptr<ReaderState> state) {
    TouchTapState touchState(queryMaxTouchX(inputFd.get()));
    uint32_t seenResetGen = mDoubleTapResetGen.load(std::memory_order_acquire);

    auto shouldExitDisarmed = [&]() -> bool {
        std::lock_guard<std::mutex> armedLock(mArmedMutex);
        if (!mArmed && !mDoubleTapArmed) {
            mReaderAlive = false;
            return true;
        }
        return false;
    };

    auto isDoubleTapArmed = [&]() -> bool {
        std::lock_guard<std::mutex> armedLock(mArmedMutex);
        return mDoubleTapArmed;
    };

    pollfd pfds[2] = {
            {.fd = inputFd.get(), .events = POLLIN, .revents = 0},
            {.fd = wakeupFd, .events = POLLIN, .revents = 0},
    };

    while (!state->stop.load(std::memory_order_acquire)) {
        if (shouldExitDisarmed()) {
            break;
        }

        pfds[0].revents = 0;
        pfds[1].revents = 0;
        if (pollNoIntr(pfds, 2) < 0) {
            ALOGE("poll failed: %s", strerror(errno));
            break;
        }
        if (state->stop.load(std::memory_order_acquire) ||
            (pfds[1].revents & (POLLIN | kPollErrorMask))) {
            break;
        }
        if (pfds[0].revents & kPollErrorMask) {
            ALOGE("input fd error state: revents=0x%x",
                  static_cast<unsigned int>(pfds[0].revents));
            break;
        }
        if (!(pfds[0].revents & POLLIN)) {
            continue;
        }

        std::array<input_event, kInputEventBatchSize> events{};
        const ssize_t bytes = read(inputFd.get(), events.data(),
                                   events.size() * sizeof(input_event));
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
        if (static_cast<size_t>(bytes) < sizeof(input_event)) {
            ALOGW("ignoring truncated input event read (%zd bytes)", bytes);
            continue;
        }

        const uint32_t gen = mDoubleTapResetGen.load(std::memory_order_acquire);
        if (gen != seenResetGen) {
            seenResetGen = gen;
            touchState.reset();
        }

        const size_t count = static_cast<size_t>(bytes) / sizeof(input_event);
        for (size_t i = 0; i < count; i++) {
            const TouchAction action = touchState.processEvent(events[i], isDoubleTapArmed);
            if (action == TouchAction::FodPress) {
                reportPress();
            } else if (action == TouchAction::DoubleTap) {
                reportDoubleTap();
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
}

bool UdfpsSensorSubHal::postWakeupEvent(const Event& event) {
    sp<IHalProxyCallback> callback;
    {
        std::lock_guard<std::mutex> lock(mCallbackMutex);
        callback = mCallback;
    }
    if (callback == nullptr) {
        return false;
    }

    std::vector<Event> events{event};
    callback->postEvents(events, callback->createScopedWakelock(true));
    return true;
}

void UdfpsSensorSubHal::reportPress() {
    {
        std::lock_guard<std::mutex> armedLock(mArmedMutex);
        if (!mArmed) {
            return;
        }
        mArmed = false;
    }

    Event event{};
    event.sensorHandle = mSensorInfo.sensorHandle;
    event.sensorType = mSensorInfo.type;
    event.timestamp = ::android::elapsedRealtimeNano();
    event.u.data[0] = kFodCentreX;
    event.u.data[1] = kFodCentreY;
    event.u.data[2] = kFodMajor;
    event.u.data[3] = kFodMinor;

    if (postWakeupEvent(event)) {
        ALOGI("reporting UDFPS press at %.0f,%.0f", kFodCentreX, kFodCentreY);
    }
}

void UdfpsSensorSubHal::reportDoubleTap() {
    {
        std::lock_guard<std::mutex> armedLock(mArmedMutex);
        if (!mDoubleTapArmed) {
            return;
        }
        mDoubleTapArmed = false;
    }

    Event event{};
    event.sensorHandle = mDoubleTapSensorInfo.sensorHandle;
    event.sensorType = mDoubleTapSensorInfo.type;
    event.timestamp = ::android::elapsedRealtimeNano();
    event.u.data[0] = kDoubleTapEventValue;

    if (postWakeupEvent(event)) {
        ALOGI("reporting AOD double tap");
    }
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
