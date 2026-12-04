/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

#define LOG_TAG "UdfpsHandler.degas"

#include <aidl/android/hardware/biometrics/fingerprint/BnFingerprint.h>
#include <android-base/logging.h>
#include <android-base/unique_fd.h>

#include <fcntl.h>
#include <poll.h>
#include <sys/eventfd.h>
#include <sys/ioctl.h>
#include <unistd.h>

#include <array>
#include <bitset>
#include <cerrno>
#include <chrono>
#include <condition_variable>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <mutex>
#include <optional>
#include <thread>
#include <vector>

#include "UdfpsHandler.h"
#include "mi_disp.h"
#include "xiaomi_touch.h"

using ::aidl::android::hardware::biometrics::fingerprint::AcquiredInfo;

namespace {

using Clock = std::chrono::steady_clock;

constexpr int32_t kCommandNit = 10;
constexpr int32_t kTargetBrightnessOff = 0;
constexpr int32_t kTargetBrightness1000Nit = 1;
constexpr int32_t kTargetBrightness110Nit = 6;

constexpr int32_t kCommandFodPressStatus = 1;
constexpr int32_t kParamFodPressed = 1;
constexpr int32_t kParamFodReleased = 0;

constexpr int32_t kFodStatusOff = 0;
constexpr int32_t kFodStatusOn = 1;

constexpr const char* kTouchDevPath = "/dev/xiaomi-touch";
constexpr const char* kDispFeaturePath = "/dev/mi_display/disp_feature";

constexpr std::array<int32_t, 2> kVendorFodEnableCodes = {21, 22};

constexpr size_t kMaxDispEventLength = 4096;
constexpr int kMaxDispEventFailures = 10;
constexpr int kFallbackPollTimeoutMs = 250;
constexpr short kPollErrorMask = POLLERR | POLLHUP | POLLNVAL;

constexpr auto kFodArmDelay = std::chrono::milliseconds(80);
constexpr auto kFodStuckWatchdog = std::chrono::milliseconds(2500);
constexpr auto kFodOffReassertDelay = std::chrono::milliseconds(150);

constexpr disp_base kDisplayBasePrimary = {
        .flag = 0,
        .disp_id = MI_DISP_PRIMARY,
};

constexpr bool isVendorFodEnableCode(int32_t vendorCode) {
    for (int32_t code : kVendorFodEnableCodes) {
        if (vendorCode == code) {
            return true;
        }
    }
    return false;
}

constexpr bool isStaleFdErrno(int err) {
    return err == EBADF || err == ENODEV || err == EIO;
}

constexpr int32_t decodeFodTargetBrightness(uint8_t flags) {
    if ((flags & LOCAL_HBM_UI_READY) == 0) {
        return kTargetBrightnessOff;
    }
    return (flags & FOD_LOW_BRIGHTNESS_CAPTURE) != 0 ? kTargetBrightness110Nit
                                                     : kTargetBrightness1000Nit;
}

struct ParsedDispEvent {
    disp_event base{};
    std::vector<uint8_t> data;
};

ssize_t readNoIntr(int fd, void* buf, size_t count) {
    ssize_t rc;
    do {
        rc = read(fd, buf, count);
    } while (rc < 0 && errno == EINTR);
    return rc;
}

int pollNoIntr(pollfd* fds, nfds_t nfds, int timeoutMs) {
    int rc;
    do {
        rc = poll(fds, nfds, timeoutMs);
    } while (rc < 0 && errno == EINTR);
    return rc;
}

template <typename Arg>
int ioctlNoIntr(int fd, unsigned int request, Arg arg) {
    int rc;
    do {
        rc = ioctl(fd, request, arg);
    } while (rc < 0 && errno == EINTR);
    return rc;
}

class ScopedDispEventSubscription {
  public:
    ScopedDispEventSubscription() = default;
    ~ScopedDispEventSubscription() {
        if (mRegistered && mFd.get() >= 0) {
            (void)ioctlNoIntr(mFd.get(), MI_DISP_IOCTL_DEREGISTER_EVENT, &mReq);
        }
    }

    ScopedDispEventSubscription(const ScopedDispEventSubscription&) = delete;
    ScopedDispEventSubscription& operator=(const ScopedDispEventSubscription&) = delete;
    ScopedDispEventSubscription(ScopedDispEventSubscription&& other) noexcept
        : mFd(std::move(other.mFd)), mReq(other.mReq), mRegistered(other.mRegistered) {
        other.mRegistered = false;
    }
    ScopedDispEventSubscription& operator=(ScopedDispEventSubscription&& other) noexcept {
        if (this != &other) {
            if (mRegistered && mFd.get() >= 0) {
                (void)ioctlNoIntr(mFd.get(), MI_DISP_IOCTL_DEREGISTER_EVENT, &mReq);
            }
            mFd = std::move(other.mFd);
            mReq = other.mReq;
            mRegistered = other.mRegistered;
            other.mRegistered = false;
        }
        return *this;
    }

    static std::optional<ScopedDispEventSubscription> openAndRegister(uint32_t eventType) {
        ScopedDispEventSubscription sub;
        sub.mFd.reset(open(kDispFeaturePath, O_RDWR | O_CLOEXEC));
        if (sub.mFd.get() < 0) {
            PLOG(ERROR) << "failed to open " << kDispFeaturePath;
            return std::nullopt;
        }
        sub.mReq = {
                .base = kDisplayBasePrimary,
                .type = eventType,
        };
        if (ioctlNoIntr(sub.mFd.get(), MI_DISP_IOCTL_REGISTER_EVENT, &sub.mReq) < 0) {
            PLOG(ERROR) << "failed to register display event type " << eventType;
            return std::nullopt;
        }
        sub.mRegistered = true;
        return sub;
    }

    int fd() const { return mFd.get(); }

  private:
    android::base::unique_fd mFd;
    disp_event_req mReq{};
    bool mRegistered{false};
};

void signalEventFd(int fd) {
    if (fd < 0) {
        return;
    }
    const uint64_t wake = 1;
    ssize_t rc;
    do {
        rc = write(fd, &wake, sizeof(wake));
    } while (rc < 0 && errno == EINTR);
    if (rc < 0 && errno != EAGAIN) {
        PLOG(WARNING) << "failed to signal wakeup eventfd";
    }
}

std::optional<ParsedDispEvent> parseDispEvent(int fd) {
    std::array<uint8_t, kMaxDispEventLength> buf{};
    const ssize_t bytes = readNoIntr(fd, buf.data(), buf.size());
    if (bytes < 0) {
        PLOG(ERROR) << "failed to read display event";
        return std::nullopt;
    }
    if (bytes == 0 || static_cast<size_t>(bytes) < sizeof(disp_event)) {
        LOG(ERROR) << "unexpected display event size: " << bytes;
        return std::nullopt;
    }

    disp_event header{};
    std::memcpy(&header, buf.data(), sizeof(header));
    if (header.length < sizeof(disp_event) || header.length > static_cast<size_t>(bytes)) {
        LOG(ERROR) << "invalid display event length: " << header.length << " (read " << bytes
                   << " bytes)";
        return std::nullopt;
    }

    ParsedDispEvent event;
    event.base = header;
    const size_t dataLength = header.length - sizeof(disp_event);
    if (dataLength > 0) {
        event.data.assign(buf.data() + sizeof(disp_event),
                          buf.data() + sizeof(disp_event) + dataLength);
    }
    return event;
}

}

class XiaomiDegasUdfpsHandler : public UdfpsHandler {
  public:
    ~XiaomiDegasUdfpsHandler() override { stopThreads(); }

    void init(fingerprint_device_t* device) override {
        stopThreads();

        {
            std::lock_guard<std::mutex> lock(mStateMutex);
            mDevice = device;
            mStopping = false;
            mEventThreadBroken = false;
            mFingerDown = false;
            mFallbackNitSent = false;
            mArmDeadline.reset();
            mWatchdogDeadline.reset();
            mReassertDeadline.reset();

            ensureTouchFdLocked();
            ensureDispFdLocked();
        }

        mEventWakeupFd.reset(eventfd(0, EFD_NONBLOCK | EFD_CLOEXEC));
        if (mEventWakeupFd.get() < 0) {
            PLOG(ERROR) << "failed to create display event wakeup fd";
        }

        mTimerThread = std::thread(&XiaomiDegasUdfpsHandler::timerLoop, this);
        mEventThread = std::thread(&XiaomiDegasUdfpsHandler::eventLoop, this, mEventWakeupFd.get());
    }

    void onFingerDown(uint32_t x, uint32_t y, float, float) override {
        LOG(INFO) << __func__ << " x: " << x << ", y: " << y;

        std::lock_guard<std::mutex> lock(mStateMutex);
        const uint64_t generation = ++mFodGeneration;
        mFingerDown = true;
        mFallbackNitSent = false;
        mReassertDeadline.reset();

        sendExtCmdLocked(kCommandFodPressStatus, kParamFodPressed);
        setLocalHbmLocked(LHBM_TARGET_BRIGHTNESS_WHITE_1000NIT);
        setFodStatusLocked(true);

        const auto now = Clock::now();
        if (mEventThreadBroken) {
            mArmDeadline = now + kFodArmDelay;
            mArmGen = generation;
        } else {
            mArmDeadline.reset();
        }

        mWatchdogDeadline = now + kFodStuckWatchdog;
        mWatchdogGen = generation;
        mStateCv.notify_one();
    }

    void onFingerUp() override {
        LOG(INFO) << __func__;

        std::lock_guard<std::mutex> lock(mStateMutex);
        handleFingerUpLocked();
    }

    void onAcquired(int32_t result, int32_t vendorCode) override {
        LOG(DEBUG) << __func__ << " result: " << result << " vendorCode: " << vendorCode;

        std::lock_guard<std::mutex> lock(mStateMutex);
        const auto acquired = static_cast<AcquiredInfo>(result);
        switch (acquired) {
            case AcquiredInfo::GOOD:
                handleFingerUpLocked();
                setFodStatusLocked(false);
                break;
            case AcquiredInfo::PARTIAL:
            case AcquiredInfo::INSUFFICIENT:
            case AcquiredInfo::SENSOR_DIRTY:
            case AcquiredInfo::TOO_SLOW:
            case AcquiredInfo::TOO_FAST:
            case AcquiredInfo::TOO_DARK:
            case AcquiredInfo::TOO_BRIGHT:
            case AcquiredInfo::IMMOBILE:
            case AcquiredInfo::LIFT_TOO_SOON:
                handleFingerUpLocked();
                break;
            default:
                break;
        }

        if (acquired == AcquiredInfo::VENDOR && isVendorFodEnableCode(vendorCode)) {
            setFodStatusLocked(true);
        }
    }

    void cancel() override {
        LOG(INFO) << __func__;

        std::lock_guard<std::mutex> lock(mStateMutex);
        handleFingerUpLocked();
        setFodStatusLocked(false);
    }

  private:
    void stopThreads() {
        int wakeupFd = -1;
        {
            std::lock_guard<std::mutex> lock(mStateMutex);
            mStopping = true;
            mArmDeadline.reset();
            mWatchdogDeadline.reset();
            mReassertDeadline.reset();
            wakeupFd = mEventWakeupFd.get();
        }
        mStateCv.notify_all();
        signalEventFd(wakeupFd);

        if (mTimerThread.joinable()) {
            mTimerThread.join();
        }
        if (mEventThread.joinable()) {
            mEventThread.join();
        }
        mEventWakeupFd.reset();
    }

    void markEventThreadBroken() {
        std::lock_guard<std::mutex> lock(mStateMutex);
        mEventThreadBroken = true;
        if (mFingerDown && !mFallbackNitSent && !mArmDeadline) {
            mArmDeadline = Clock::now() + kFodArmDelay;
            mArmGen = mFodGeneration;
            mStateCv.notify_one();
        }
    }

    bool isStopping() {
        std::lock_guard<std::mutex> lock(mStateMutex);
        return mStopping;
    }

    bool dispatchDispEvent(const ParsedDispEvent& event) {
        if (event.base.type != MI_DISP_EVENT_FOD) {
            LOG(ERROR) << "unexpected display event: " << event.base.type;
            return true;
        }

        if (event.data.empty()) {
            LOG(ERROR) << "display FOD event missing payload";
            return true;
        }

        const uint8_t value = event.data[0];
        LOG(DEBUG) << "received data: " << std::bitset<8>(value);

        const bool localHbmUiReady = (value & LOCAL_HBM_UI_READY) != 0;
        const int32_t targetBrightness = decodeFodTargetBrightness(value);

        std::lock_guard<std::mutex> lock(mStateMutex);
        if (mStopping) {
            return false;
        }
        if (localHbmUiReady) {
            mArmDeadline.reset();
            mFallbackNitSent = true;
        }
        sendExtCmdLocked(kCommandNit, targetBrightness);
        return true;
    }

    void eventLoop(int wakeupFd) {
        auto subscription = ScopedDispEventSubscription::openAndRegister(MI_DISP_EVENT_FOD);
        if (!subscription) {
            markEventThreadBroken();
            return;
        }

        pollfd pfds[2] = {
                {.fd = subscription->fd(), .events = POLLIN, .revents = 0},
                {.fd = wakeupFd, .events = POLLIN, .revents = 0},
        };
        const nfds_t nfds = (wakeupFd >= 0) ? 2 : 1;
        const int pollTimeoutMs = (wakeupFd >= 0) ? -1 : kFallbackPollTimeoutMs;

        int failures = 0;
        while (true) {
            pfds[0].revents = 0;
            pfds[1].revents = 0;
            const int rc = pollNoIntr(pfds, nfds, pollTimeoutMs);
            if (rc < 0) {
                PLOG(ERROR) << "failed to poll " << kDispFeaturePath
                            << ", giving up (fallback NIT in use)";
                markEventThreadBroken();
                return;
            }
            if (rc == 0) {
                if (isStopping()) {
                    return;
                }
                continue;
            }

            if (nfds == 2 && (pfds[1].revents & (POLLIN | kPollErrorMask))) {
                return;
            }

            if (pfds[0].revents & kPollErrorMask) {
                LOG(ERROR) << "disp event fd in error state, revents: 0x" << std::hex
                           << static_cast<unsigned int>(pfds[0].revents) << std::dec
                           << ", giving up (fallback NIT in use)";
                markEventThreadBroken();
                return;
            }

            if (!(pfds[0].revents & POLLIN)) {
                continue;
            }

            const auto event = parseDispEvent(subscription->fd());
            if (!event) {
                if (++failures >= kMaxDispEventFailures) {
                    LOG(ERROR) << "too many malformed disp events, giving up (fallback NIT in use)";
                    markEventThreadBroken();
                    return;
                }
                continue;
            }
            failures = 0;

            if (!dispatchDispEvent(*event)) {
                return;
            }
        }
    }

    std::optional<Clock::time_point> nextTimerDeadlineLocked() const {
        std::optional<Clock::time_point> nextDeadline;
        auto consider = [&](const std::optional<Clock::time_point>& tp) {
            if (tp && (!nextDeadline || *tp < *nextDeadline)) {
                nextDeadline = tp;
            }
        };
        consider(mArmDeadline);
        consider(mWatchdogDeadline);
        consider(mReassertDeadline);
        return nextDeadline;
    }

    void timerLoop() {
        std::unique_lock<std::mutex> lock(mStateMutex);
        while (!mStopping) {
            const auto nextDeadline = nextTimerDeadlineLocked();

            if (!nextDeadline) {
                mStateCv.wait(lock, [this]() {
                    return mStopping || mArmDeadline.has_value() || mWatchdogDeadline.has_value() ||
                           mReassertDeadline.has_value();
                });
                continue;
            }

            const auto now = Clock::now();
            if (*nextDeadline > now) {
                mStateCv.wait_until(lock, *nextDeadline);
                continue;
            }

            if (mArmDeadline && *mArmDeadline <= now) {
                mArmDeadline.reset();
                if (mArmGen == mFodGeneration && mFingerDown && mEventThreadBroken) {
                    mFallbackNitSent = true;
                    sendExtCmdLocked(kCommandNit, kTargetBrightness1000Nit);
                }
            }

            if (mWatchdogDeadline && *mWatchdogDeadline <= now) {
                mWatchdogDeadline.reset();
                if (mWatchdogGen == mFodGeneration && mFingerDown) {
                    LOG(INFO) << "FOD watchdog: no finger-up, forcing LHBM off";
                    mArmDeadline.reset();
                    mFingerDown = false;
                    ++mFodGeneration;
                    setLocalHbmLocked(LHBM_TARGET_BRIGHTNESS_OFF_FINGER_UP);
                    if (mEventThreadBroken) {
                        sendExtCmdLocked(kCommandNit, kTargetBrightnessOff);
                    }
                    sendExtCmdLocked(kCommandFodPressStatus, kParamFodReleased);
                }
            }

            if (mReassertDeadline && *mReassertDeadline <= now) {
                mReassertDeadline.reset();
                if (mReassertGen == mFodGeneration && !mFingerDown) {
                    setLocalHbmLocked(LHBM_TARGET_BRIGHTNESS_OFF_FINGER_UP);
                    if (mEventThreadBroken) {
                        sendExtCmdLocked(kCommandNit, kTargetBrightnessOff);
                    }
                }
            }
        }
    }

    void handleFingerUpLocked() {
        const uint64_t generation = ++mFodGeneration;
        const bool wasDown = mFingerDown;
        mFingerDown = false;
        mFallbackNitSent = false;
        mArmDeadline.reset();
        mWatchdogDeadline.reset();

        sendExtCmdLocked(kCommandFodPressStatus, kParamFodReleased);
        setLocalHbmLocked(LHBM_TARGET_BRIGHTNESS_OFF_FINGER_UP);
        if (mEventThreadBroken) {
            sendExtCmdLocked(kCommandNit, kTargetBrightnessOff);
        }

        if (wasDown) {
            mReassertDeadline = Clock::now() + kFodOffReassertDelay;
            mReassertGen = generation;
            mStateCv.notify_one();
        } else {
            mReassertDeadline.reset();
        }
    }

    void sendExtCmdLocked(int32_t cmd, int32_t param) {
        if (mDevice == nullptr || mDevice->extCmd == nullptr) {
            return;
        }
        mDevice->extCmd(mDevice, cmd, param);
    }

    bool ensureDispFdLocked() {
        if (mDispFd.get() >= 0) {
            return true;
        }
        mDispFd.reset(open(kDispFeaturePath, O_RDWR | O_CLOEXEC));
        if (mDispFd.get() < 0) {
            PLOG(ERROR) << "failed to open " << kDispFeaturePath;
            return false;
        }
        return true;
    }

    bool ensureTouchFdLocked() {
        if (mTouchFd.get() >= 0) {
            return true;
        }
        android::base::unique_fd fd(open(kTouchDevPath, O_RDWR | O_CLOEXEC));
        if (fd.get() < 0) {
            PLOG(ERROR) << "failed to open " << kTouchDevPath;
            return false;
        }
        if (ioctlNoIntr(fd.get(), TOUCH_IOC_SELECT_TOUCH_ID,
                        static_cast<unsigned long>(MI_DISP_PRIMARY)) < 0) {
            PLOG(ERROR) << "failed to select touch id " << MI_DISP_PRIMARY << " on "
                        << kTouchDevPath;
            return false;
        }
        mTouchFd = std::move(fd);
        return true;
    }

    void setLocalHbmLocked(uint32_t value) {
        if (!ensureDispFdLocked()) {
            return;
        }
        disp_local_hbm_req req = {
                .base = kDisplayBasePrimary,
                .local_hbm_value = value,
        };
        if (ioctlNoIntr(mDispFd.get(), MI_DISP_IOCTL_SET_LOCAL_HBM, &req) < 0) {
            const int err = errno;
            PLOG(ERROR) << "MI_DISP_IOCTL_SET_LOCAL_HBM(" << value << ") failed";
            if (isStaleFdErrno(err)) {
                mDispFd.reset();
            }
        }
    }

    bool setTouchModeLocked(MODE_TYPE mode, int32_t value) {
        if (!ensureTouchFdLocked()) {
            return false;
        }
        common_data_t data{};
        data.touch_id = static_cast<int8_t>(MI_DISP_PRIMARY);
        data.cmd = SET_CUR_VALUE;
        data.mode = static_cast<uint16_t>(mode);
        data.data_len = 1;
        data.data_buf[0] = value;
        if (ioctlNoIntr(mTouchFd.get(), TOUCH_IOC_COMMON_DATA, &data) < 0) {
            const int err = errno;
            PLOG(ERROR) << "TOUCH_IOC_COMMON_DATA(mode=" << static_cast<uint16_t>(mode)
                        << ", value=" << value << ") failed";
            if (isStaleFdErrno(err)) {
                mTouchFd.reset();
            }
            return false;
        }
        return true;
    }

    void setFodStatusLocked(bool enabled) {
        setTouchModeLocked(Touch_Fod_Enable, enabled ? kFodStatusOn : kFodStatusOff);
    }

    std::mutex mStateMutex;
    std::condition_variable mStateCv;
    fingerprint_device_t* mDevice{nullptr};
    android::base::unique_fd mTouchFd;
    android::base::unique_fd mDispFd;
    android::base::unique_fd mEventWakeupFd;

    bool mStopping{false};
    bool mEventThreadBroken{false};
    bool mFingerDown{false};
    bool mFallbackNitSent{false};
    uint64_t mFodGeneration{0};

    std::optional<Clock::time_point> mArmDeadline;
    uint64_t mArmGen{0};
    std::optional<Clock::time_point> mWatchdogDeadline;
    uint64_t mWatchdogGen{0};
    std::optional<Clock::time_point> mReassertDeadline;
    uint64_t mReassertGen{0};

    std::thread mTimerThread;
    std::thread mEventThread;
};

static UdfpsHandler* create() {
    return new XiaomiDegasUdfpsHandler();
}

static void destroy(UdfpsHandler* handler) {
    delete handler;
}

extern "C" UdfpsHandlerFactory UDFPS_HANDLER_FACTORY = {
        .create = create,
        .destroy = destroy,
};
