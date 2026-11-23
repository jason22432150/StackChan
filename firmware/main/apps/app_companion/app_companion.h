/*
 * SPDX-FileCopyrightText: 2026 M5Stack Technology CO LTD
 *
 * SPDX-License-Identifier: MIT
 */
#pragma once
#include "companion_audio_session.h"
#include "companion_client.h"
#include "companion_executor.h"
#include <mooncake.h>
#include <smooth_lvgl.hpp>
#include <cstdint>
#include <memory>
#include <string>

/**
 * @brief StackChan Companion App（Phase 2：連線／UI／雙向音訊骨架）
 *
 * - 連線 Pi WebSocket（hello／heartbeat）
 * - 顯示文字／表情／動畫標籤、限位轉頭
 * - 觸控 TALK 收音上行；觸控 STOP 立即停播並取消回合
 * - 退出時關閉 socket、釋放 Codec、停止馬達；不改 Xiaozhi、不寫 eFuse
 */
class AppCompanion : public mooncake::AppAbility {
public:
    AppCompanion();

    void onCreate() override;
    void onOpen() override;
    void onRunning() override;
    void onClose() override;

private:
    using Container = smooth_ui_toolkit::lvgl_cpp::Container;
    using Label     = smooth_ui_toolkit::lvgl_cpp::Label;
    using Button    = smooth_ui_toolkit::lvgl_cpp::Button;

    std::unique_ptr<Container> _root;
    std::unique_ptr<Label> _status;  // 頂部精簡狀態；字幕改由 avatar 說話泡泡顯示
    std::unique_ptr<Button> _talk_button;
    std::unique_ptr<Button> _stop_button;

    std::unique_ptr<companion::CompanionClient> _client;
    std::unique_ptr<companion::AudioSession> _audio;
    companion::CompanionExecutor _executor;

    uint32_t _status_tick_ms    = 0;
    uint32_t _reconnect_tick_ms = 0;
    uint32_t _opened_at_ms      = 0;
    int _idle_modifier_id       = -1;
    bool _ui_ready              = false;
    bool _avatar_ready          = false;
    companion::LinkState _last_link = companion::LinkState::Idle;

    std::string _pi_ws_url;
    std::string _pi_token;

    void load_settings();
    void create_ui();
    void destroy_ui();
    void setup_avatar();
    void raise_overlays();
    void teardown_avatar();
    void start_client();
    void handle_talk_touch();
    void handle_stop_touch();
    void drain_audio_frames();
    void drain_commands_locked();
    void refresh_status_labels_locked();
    void update_offline_idle_locked();
};
