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
#include <deque>
#include <mutex>
#include <optional>
#include <thread>
#include <vector>

#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wunused-parameter"
#include "UdfpsHandler.h"
#pragma clang diagnostic pop

#include "mi_disp.h"
#include "xiaomi_touch.h"

#define COMMAND_NIT 10
#define TARGET_BRIGHTNESS_OFF 0
#define TARGET_BRIGHTNESS_1000NIT 1
#define TARGET_BRIGHTNESS_110NIT 6

#define COMMAND_FOD_PRESS_STATUS 1
#define PARAM_FOD_PRESSED 1
#define PARAM_FOD_RELEASED 0

#define FOD_STATUS_OFF 0
#define FOD_STATUS_ON 1

#define TOUCH_DEV_PATH "/dev/xiaomi-touch"
#define DISP_FEATURE_PATH "/dev/mi_display/disp_feature"

using ::aidl::android::hardware::biometrics::fingerprint::AcquiredInfo;

namespace {
using Clock = std::chrono::steady_clock;

constexpr size_t kMaxDispEventLength = 4096;
constexpr int kMaxDispEventFailures = 10;

constexpr auto kFodArmDelay = std::chrono::milliseconds(80);
constexpr auto kFodStuckWatchdog = std::chrono::milliseconds(2500);
constexpr auto kFodOffReassertDelay = std::chrono::milliseconds(150);

const disp_base kDisplayBasePrimary = {
        .flag = 0,
        .disp_id = MI_DISP_PRIMARY,
};

struct ExtCmd {
    int32_t cmd;
    int32_t param;
};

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

template <typename Arg>
int ioctlNoIntr(int fd, unsigned int request, Arg arg) {
    int rc;
    do {
        rc = ioctl(fd, request, arg);
    } while (rc < 0 && errno == EINTR);
    return rc;
}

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

}  // namespace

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
            mNitOnSent = false;
            mNitOnByTimer = false;
            mReassertNitOff = false;
            mExtCmds.clear();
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

        mExtCmdThread = std::thread(&XiaomiDegasUdfpsHandler::extCmdLoop, this);
        mTimerThread = std::thread(&XiaomiDegasUdfpsHandler::timerLoop, this);
        mEventThread = std::thread(&XiaomiDegasUdfpsHandler::eventLoop, this, mEventWakeupFd.get());
    }

    void onFingerDown(uint32_t x, uint32_t y, float /*minor*/, float /*major*/) override {
        LOG(INFO) << __func__ << " x: " << x << ", y: " << y;

        std::lock_guard<std::mutex> lock(mStateMutex);
        const uint64_t generation = ++mFodGeneration;
        mFingerDown = true;
        mNitOnSent = false;
        mNitOnByTimer = false;
        mReassertDeadline.reset();

        sendExtCmdLocked(COMMAND_FOD_PRESS_STATUS, PARAM_FOD_PRESSED);
        setLocalHbmLocked(LHBM_TARGET_BRIGHTNESS_WHITE_1000NIT);
        setFodStatusLocked(true);

        const auto now = Clock::now();
        mArmDeadline = now + kFodArmDelay;
        mArmGen = generation;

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

        if (acquired == AcquiredInfo::VENDOR && (vendorCode == 21 || vendorCode == 22)) {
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
        mExtCmdCv.notify_all();
        signalEventFd(wakeupFd);

        if (mTimerThread.joinable()) {
            mTimerThread.join();
        }
        if (mEventThread.joinable()) {
            mEventThread.join();
        }
        if (mExtCmdThread.joinable()) {
            mExtCmdThread.join();
        }
        mEventWakeupFd.reset();
    }

    void markEventThreadBroken() {
        std::lock_guard<std::mutex> lock(mStateMutex);
        mEventThreadBroken = true;
        if (mFingerDown && !mNitOnSent && !mArmDeadline) {
            mArmDeadline = Clock::now() + kFodArmDelay;
            mArmGen = mFodGeneration;
            mStateCv.notify_one();
        }
    }

    void eventLoop(int wakeupFd) {
        android::base::unique_fd fd(open(DISP_FEATURE_PATH, O_RDWR | O_CLOEXEC));
        if (fd.get() < 0) {
            PLOG(ERROR) << "failed to open " << DISP_FEATURE_PATH;
            markEventThreadBroken();
            return;
        }

        disp_event_req displayEventRequest = {
                .base = kDisplayBasePrimary,
                .type = MI_DISP_EVENT_FOD,
        };
        if (ioctlNoIntr(fd.get(), MI_DISP_IOCTL_REGISTER_EVENT, &displayEventRequest) < 0) {
            PLOG(ERROR) << "failed to register FOD display event";
            markEventThreadBroken();
            return;
        }

        pollfd pfds[2] = {
                {.fd = fd.get(), .events = POLLIN, .revents = 0},
                {.fd = wakeupFd, .events = POLLIN, .revents = 0},
        };
        const nfds_t nfds = (wakeupFd >= 0) ? 2 : 1;

        int failures = 0;
        while (true) {
            pfds[0].revents = 0;
            pfds[1].revents = 0;
            const int rc = poll(pfds, nfds, -1);
            if (rc < 0) {
                if (errno == EINTR) {
                    continue;
                }
                PLOG(ERROR) << "failed to poll " << DISP_FEATURE_PATH
                            << ", giving up (fallback NIT in use)";
                markEventThreadBroken();
                return;
            }

            if (nfds == 2 && (pfds[1].revents & (POLLIN | POLLERR | POLLHUP | POLLNVAL))) {
                return;
            }

            if (pfds[0].revents & (POLLERR | POLLHUP | POLLNVAL)) {
                LOG(ERROR) << "disp event fd in error state, revents: 0x" << std::hex
                           << static_cast<unsigned int>(pfds[0].revents) << std::dec
                           << ", giving up (fallback NIT in use)";
                markEventThreadBroken();
                return;
            }

            if (!(pfds[0].revents & POLLIN)) {
                continue;
            }

            const auto event = parseDispEvent(fd.get());
            if (!event) {
                if (++failures >= kMaxDispEventFailures) {
                    LOG(ERROR) << "too many malformed disp events, giving up (fallback NIT in use)";
                    markEventThreadBroken();
                    return;
                }
                continue;
            }
            failures = 0;

            if (event->base.type != MI_DISP_EVENT_FOD) {
                LOG(ERROR) << "unexpected display event: " << event->base.type;
                continue;
            }

            if (event->data.empty()) {
                LOG(ERROR) << "display FOD event missing payload";
                continue;
            }

            const uint8_t value = event->data[0];
            LOG(DEBUG) << "received data: " << std::bitset<8>(value);

            const bool localHbmUiReady = (value & LOCAL_HBM_UI_READY) != 0;
            const bool requestLowBrightnessCapture = (value & FOD_LOW_BRIGHTNESS_CAPTURE) != 0;
            const int32_t targetBrightness =
                    localHbmUiReady ? (requestLowBrightnessCapture ? TARGET_BRIGHTNESS_110NIT
                                                                   : TARGET_BRIGHTNESS_1000NIT)
                                    : TARGET_BRIGHTNESS_OFF;

            std::lock_guard<std::mutex> lock(mStateMutex);
            if (mStopping) {
                return;
            }
            if (localHbmUiReady) {
                mArmDeadline.reset();
                mNitOnSent = true;
            }
            sendExtCmdLocked(COMMAND_NIT, targetBrightness);
        }
    }

    void timerLoop() {
        std::unique_lock<std::mutex> lock(mStateMutex);
        while (!mStopping) {
            std::optional<Clock::time_point> nextDeadline;
            auto consider = [&](const std::optional<Clock::time_point>& tp) {
                if (tp && (!nextDeadline || *tp < *nextDeadline)) {
                    nextDeadline = tp;
                }
            };
            consider(mArmDeadline);
            consider(mWatchdogDeadline);
            consider(mReassertDeadline);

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
                if (mArmGen == mFodGeneration && mFingerDown && !mNitOnSent) {
                    mNitOnSent = true;
                    mNitOnByTimer = true;
                    sendExtCmdLocked(COMMAND_NIT, TARGET_BRIGHTNESS_1000NIT);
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
                    if (mEventThreadBroken || mNitOnByTimer) {
                        sendExtCmdLocked(COMMAND_NIT, TARGET_BRIGHTNESS_OFF);
                    }
                    mNitOnByTimer = false;
                    sendExtCmdLocked(COMMAND_FOD_PRESS_STATUS, PARAM_FOD_RELEASED);
                }
            }

            if (mReassertDeadline && *mReassertDeadline <= now) {
                mReassertDeadline.reset();
                if (mReassertGen == mFodGeneration && !mFingerDown) {
                    setLocalHbmLocked(LHBM_TARGET_BRIGHTNESS_OFF_FINGER_UP);
                    if (mReassertNitOff) {
                        sendExtCmdLocked(COMMAND_NIT, TARGET_BRIGHTNESS_OFF);
                    }
                }
            }
        }
    }

    void handleFingerUpLocked() {
        const uint64_t generation = ++mFodGeneration;
        const bool wasDown = mFingerDown;
        const bool nitOff = mEventThreadBroken || mNitOnByTimer;
        mFingerDown = false;
        mNitOnSent = false;
        mNitOnByTimer = false;
        mArmDeadline.reset();
        mWatchdogDeadline.reset();

        sendExtCmdLocked(COMMAND_FOD_PRESS_STATUS, PARAM_FOD_RELEASED);
        setLocalHbmLocked(LHBM_TARGET_BRIGHTNESS_OFF_FINGER_UP);
        if (nitOff) {
            sendExtCmdLocked(COMMAND_NIT, TARGET_BRIGHTNESS_OFF);
        }

        if (wasDown) {
            mReassertDeadline = Clock::now() + kFodOffReassertDelay;
            mReassertGen = generation;
            mReassertNitOff = nitOff;
            mStateCv.notify_one();
        } else {
            mReassertDeadline.reset();
        }
    }

    void sendExtCmdLocked(int32_t cmd, int32_t param) {
        mExtCmds.push_back({cmd, param});
        mExtCmdCv.notify_one();
    }

    void extCmdLoop() {
        std::unique_lock<std::mutex> lock(mStateMutex);
        while (true) {
            mExtCmdCv.wait(lock, [this]() { return mStopping || !mExtCmds.empty(); });
            if (mStopping) {
                return;
            }
            const ExtCmd next = mExtCmds.front();
            mExtCmds.pop_front();
            fingerprint_device_t* device = mDevice;
            lock.unlock();
            if (device != nullptr && device->extCmd != nullptr) {
                device->extCmd(device, next.cmd, next.param);
            }
            lock.lock();
        }
    }

    bool ensureDispFdLocked() {
        if (disp_fd_.get() >= 0) {
            return true;
        }
        disp_fd_.reset(open(DISP_FEATURE_PATH, O_RDWR | O_CLOEXEC));
        if (disp_fd_.get() < 0) {
            PLOG(ERROR) << "failed to open " << DISP_FEATURE_PATH;
            return false;
        }
        return true;
    }

    bool ensureTouchFdLocked() {
        if (touch_fd_.get() >= 0) {
            return true;
        }
        android::base::unique_fd fd(open(TOUCH_DEV_PATH, O_RDWR | O_CLOEXEC));
        if (fd.get() < 0) {
            PLOG(ERROR) << "failed to open " << TOUCH_DEV_PATH;
            return false;
        }
        if (ioctlNoIntr(fd.get(), TOUCH_IOC_SELECT_TOUCH_ID,
                        static_cast<unsigned long>(MI_DISP_PRIMARY)) < 0) {
            PLOG(ERROR) << "failed to select touch id " << MI_DISP_PRIMARY << " on "
                        << TOUCH_DEV_PATH;
            return false;
        }
        touch_fd_ = std::move(fd);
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
        if (ioctlNoIntr(disp_fd_.get(), MI_DISP_IOCTL_SET_LOCAL_HBM, &req) < 0) {
            PLOG(ERROR) << "MI_DISP_IOCTL_SET_LOCAL_HBM(" << value << ") failed";
        }
    }

    void setFodStatusLocked(bool enabled) {
        if (!ensureTouchFdLocked()) {
            return;
        }
        common_data_t data{};
        data.touch_id = static_cast<int8_t>(MI_DISP_PRIMARY);
        data.cmd = SET_CUR_VALUE;
        data.mode = Touch_Fod_Enable;
        data.data_len = 1;
        data.data_buf[0] = enabled ? FOD_STATUS_ON : FOD_STATUS_OFF;
        if (ioctlNoIntr(touch_fd_.get(), TOUCH_IOC_COMMON_DATA, &data) < 0) {
            PLOG(ERROR) << "TOUCH_IOC_COMMON_DATA(Touch_Fod_Enable=" << data.data_buf[0]
                        << ") failed";
        }
    }

    std::mutex mStateMutex;
    std::condition_variable mStateCv;
    std::condition_variable mExtCmdCv;
    std::deque<ExtCmd> mExtCmds;
    fingerprint_device_t* mDevice{nullptr};
    android::base::unique_fd touch_fd_;
    android::base::unique_fd disp_fd_;
    android::base::unique_fd mEventWakeupFd;

    bool mStopping{false};
    bool mEventThreadBroken{false};
    bool mFingerDown{false};
    bool mNitOnSent{false};
    bool mNitOnByTimer{false};
    bool mReassertNitOff{false};
    uint64_t mFodGeneration{0};

    std::optional<Clock::time_point> mArmDeadline;
    uint64_t mArmGen{0};
    std::optional<Clock::time_point> mWatchdogDeadline;
    uint64_t mWatchdogGen{0};
    std::optional<Clock::time_point> mReassertDeadline;
    uint64_t mReassertGen{0};

    std::thread mExtCmdThread;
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
