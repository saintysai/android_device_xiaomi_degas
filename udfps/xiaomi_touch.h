/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

#pragma once

#include <linux/ioctl.h>
#include <stdint.h>

#ifdef __cplusplus
#include <cstddef>
#include <type_traits>
#endif

#define VALUE_TYPE_SIZE 6
#define VALUE_GRIP_SIZE 9
#define MAX_BUF_SIZE 256
#define COMMON_DATA_BUF_SIZE 128
#define BTN_INFO 0x152
#define MAX_TOUCH_ID 10
#define RAW_BUF_NUM 4
#define THP_CMD_BASE 1000

#define TOUCH_MAGIC 'T'

enum MODE_CMD {
    SET_CUR_VALUE = 0,
    GET_CUR_VALUE,
    GET_DEF_VALUE,
    GET_MIN_VALUE,
    GET_MAX_VALUE,
    GET_MODE_VALUE,
    RESET_MODE,
    SET_LONG_VALUE,
};

enum MODE_TYPE {
    Touch_Game_Mode = 0,
    Touch_Active_MODE = 1,
    Touch_UP_THRESHOLD = 2,
    Touch_Tolerance = 3,
    Touch_Aim_Sensitivity = 4,
    Touch_Tap_Stability = 5,
    Touch_Expert_Mode = 6,
    Touch_Edge_Filter = 7,
    Touch_Panel_Orientation = 8,
    Touch_Report_Rate = 9,
    Touch_Fod_Enable = 10,
    Touch_Aod_Enable = 11,
    Touch_Resist_RF = 12,
    Touch_Idle_Time = 13,
    Touch_Doubletap_Mode = 14,
    Touch_Grip_Mode = 15,
    Touch_FodIcon_Enable = 16,
    Touch_Nonui_Mode = 17,
    Touch_Debug_Level = 18,
    Touch_Power_Status = 19,
    Touch_Mode_NUM = 20,
    THP_LOCK_SCAN_MODE = THP_CMD_BASE + 0,
    THP_FOD_DOWNUP_CTL = THP_CMD_BASE + 1,
    THP_SELF_CAP_SCAN = THP_CMD_BASE + 2,
    THP_REPORT_POINT_SWITCH = THP_CMD_BASE + 3,
    THP_HAL_INIT_READY = THP_CMD_BASE + 4,
};

struct common_data_t {
    int8_t touch_id;
    uint8_t cmd;
    uint16_t mode;
    uint16_t data_len;
    uint16_t reserved;
    int32_t data_buf[COMMON_DATA_BUF_SIZE];
};

#define TOUCH_IOC_COMMON_DATA _IOWR(TOUCH_MAGIC, 0, struct common_data_t)
#define TOUCH_IOC_SELECT_TOUCH_ID _IOC(_IOC_WRITE, TOUCH_MAGIC, 3, 0)

#ifdef __cplusplus
static_assert(std::is_trivially_copyable_v<common_data_t>,
              "xiaomi_touch V2 common_data_t must be trivially copyable");
static_assert(sizeof(common_data_t) == 520, "xiaomi_touch V2 common_data_t must be 520 bytes");
static_assert(offsetof(common_data_t, touch_id) == 0, "common_data_t::touch_id ABI mismatch");
static_assert(offsetof(common_data_t, cmd) == 1, "common_data_t::cmd ABI mismatch");
static_assert(offsetof(common_data_t, mode) == 2, "common_data_t::mode ABI mismatch");
static_assert(offsetof(common_data_t, data_len) == 4, "common_data_t::data_len ABI mismatch");
static_assert(offsetof(common_data_t, reserved) == 6, "common_data_t::reserved ABI mismatch");
static_assert(offsetof(common_data_t, data_buf) == 8, "common_data_t::data_buf ABI mismatch");
static_assert(_IOC_SIZE(TOUCH_IOC_COMMON_DATA) == sizeof(common_data_t),
              "TOUCH_IOC_COMMON_DATA size mismatch");
#endif
