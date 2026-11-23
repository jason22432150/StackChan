/*
 * SPDX-FileCopyrightText: 2026 M5Stack Technology CO LTD
 *
 * SPDX-License-Identifier: MIT
 */
#include "app_companion.h"
#include <hal/hal.h>
#include <mooncake.h>
#include <mooncake_log.h>
#include <assets/assets.h>
#include <apps/common/common.h>
#include <stackchan/stackchan.h>
#include <settings.h>
#include <wifi_manager.h>
#include <cstdio>
#include <memory>

using namespace mooncake;
using namespace stackchan;
using namespace companion;

namespace {

constexpr uint32_t kThemeColor       = 0x3DAA8E;
constexpr uint32_t kThemeBorderColor = 0x1B4F44;
constexpr const char* kAppName       = "COMPANION";
constexpr uint32_t kHeartbeatMs      = 5000;
constexpr uint32_t kReconnectMs      = 5000;
// 預設由 apps/app_companion/.env 於建置時注入；無 .env 時用下方後備值
#ifndef COMPANION_DEFAULT_PI_WS_URL
#define COMPANION_DEFAULT_PI_WS_URL "ws://192.168.1.1:8765/ws/device"
#endif
#ifndef COMPANION_DEFAULT_PI_TOKEN
#define COMPANION_DEFAULT_PI_TOKEN ""
#endif
constexpr const char* kDefaultWsUrl = COMPANION_DEFAULT_PI_WS_URL;
constexpr const char* kDefaultToken = COMPANION_DEFAULT_PI_TOKEN;

const char* LinkStateLabel(LinkState state)
{
    switch (state) {
        case LinkState::Connecting:
            return "connecting";
        case LinkState::Online:
            return "online";
        case LinkState::Offline:
            return "offline";
        case LinkState::Idle:
        default:
            return "idle";
    }
}

}  // namespace

AppCompanion::AppCompanion()
{
    setAppInfo().name = kAppName;
    static auto icon            = assets::get_image("icon_bell.bin");
    setAppInfo().icon           = (void*)&icon;
    static uint32_t theme_color = kThemeColor;
    setAppInfo().userData       = (void*)&theme_color;
}

void AppCompanion::onCreate()
{
    mclog::tagInfo(getAppInfo().name, "on create");
}

void AppCompanion::onOpen()
{
    mclog::tagInfo(getAppInfo().name, "on open");
    load_settings();

    // 與原廠 Avatar 相同：先啟動 Wi-Fi／lwIP，再建立 WebSocket。
    // 否則 WebSocket::Connect → getaddrinfo 會觸發 tcpip Invalid mbox assert 並重啟。
    std::unique_ptr<view::LoadingPage> loading_page;
    {
        LvglLockGuard lock;
        loading_page = std::make_unique<view::LoadingPage>(kThemeBorderColor, kThemeColor);
        loading_page->setMessage("Starting\nWi-Fi...");
    }
    GetHAL().startNetwork([&](std::string_view msg) {
        LvglLockGuard lock;
        if (loading_page) {
            loading_page->setMessage(msg);
        }
    });
    {
        LvglLockGuard lock;
        loading_page.reset();
    }

    // 順序必須與原廠 Avatar 一致：先建臉，再建立 home／status，否則全螢幕
    // avatar 會蓋住返回主頁按鈕，導致無法觸發 close()。
    create_ui();
    setup_avatar();
    {
        LvglLockGuard lock;
        raise_overlays();
        view::create_home_indicator([this]() { close(); }, kThemeColor, kThemeBorderColor);
        view::create_status_bar(kThemeColor, kThemeBorderColor);
    }
    start_client();
    _opened_at_ms      = GetHAL().millis();
    _status_tick_ms    = _opened_at_ms;
    _reconnect_tick_ms = _opened_at_ms;
}

void AppCompanion::onRunning()
{
    if (!_ui_ready) {
        return;
    }

    if (_client) {
        _client->tickHeartbeat(GetHAL().millis(), kHeartbeatMs);
    }

    const auto link = _client ? _client->linkState() : LinkState::Idle;

    // 離線重連：不可在 Connect 進行中再次 start（stop/join 會堵死主迴圈 → IDLE0 WDT）
    if (link == LinkState::Offline && GetHAL().millis() - _reconnect_tick_ms > kReconnectMs) {
        _reconnect_tick_ms = GetHAL().millis();
        if (!WifiManager::GetInstance().IsConnected()) {
            mclog::tagWarn(getAppInfo().name, "wifi down, skip ws reconnect");
        } else if (_client && _client->isConnectInFlight()) {
            mclog::tagInfo(getAppInfo().name, "connect in flight, skip retry");
        } else {
            mclog::tagInfo(getAppInfo().name, "retry connect");
            start_client();
        }
    }

    // 音訊影格入隊不需 LVGL lock，避免拉長持鎖時間
    drain_audio_frames();

    // 與原廠 Avatar 相同：整段 UI／avatar 更新持 LVGL lock，避免無鎖 setPos 拖死 CPU0
    {
        LvglLockGuard lock;
        drain_commands_locked();

        GetStackChan().update();
        view::update_home_indicator();
        view::update_status_bar();

        if (link != _last_link) {
            _last_link = link;
            update_offline_idle_locked();
            refresh_status_labels_locked();
        }

        if (GetHAL().millis() - _status_tick_ms > 1000) {
            _status_tick_ms = GetHAL().millis();
            refresh_status_labels_locked();
        }
    }
}

void AppCompanion::onClose()
{
    mclog::tagInfo(getAppInfo().name, "on close");
    // STOP 優先：先停本機動作／音訊，再斷線通知 Pi；釋放 Codec 給原廠
    _executor.stopAll("app_close");
    if (_audio) {
        _audio->releaseCodec();
        _audio.reset();
    }
    if (_client) {
        _client->stop();
        _client.reset();
    }
    teardown_avatar();
    destroy_ui();
    // 與 Avatar／Dance 相同：Wi-Fi／WS 啟動後以 warm reboot 回到 Launcher
    // index 對應 main.cpp 未過濾 app 列表（0=AI.AGENT … 6=COMPANION）
    GetHAL().requestWarmReboot(6);
}

void AppCompanion::load_settings()
{
    // 一般 NVS，不寫 eFuse；未設定時使用建置期 .env／後備預設
    Settings settings("companion", false);
    _pi_ws_url = settings.GetString("pi_ws_url", kDefaultWsUrl);
    _pi_token  = settings.GetString("pi_token", kDefaultToken);
}

void AppCompanion::create_ui()
{
    LvglLockGuard lock;

    _root = std::make_unique<Container>(lv_screen_active());
    _root->setSize(lv_pct(100), lv_pct(100));
    _root->setBgColor(lv_color_hex(0x102A26));
    _root->setBorderWidth(0);
    _root->setRadius(0);
    _root->removeFlag(LV_OBJ_FLAG_SCROLLABLE);

    // 畫面以臉為主：只留頂部狀態＋右下 STOP，避免與眼睛／說話泡泡重疊
    _status = std::make_unique<Label>(_root->get());
    _status->setText("starting...");
    _status->setTextColor(lv_color_hex(0xA6D9CB));
    _status->setTextAlign(LV_TEXT_ALIGN_CENTER);
    _status->setWidth(300);
    _status->align(LV_ALIGN_TOP_MID, 0, 26);

    _talk_button = std::make_unique<Button>(_root->get());
    _talk_button->setSize(72, 32);
    // 左下角 TALK：觸控啟動收音（Phase 2 第一喚醒入口）
    _talk_button->align(LV_ALIGN_BOTTOM_LEFT, 8, -12);
    _talk_button->label().setText("TALK");
    _talk_button->onClick().connect([this]() { handle_talk_touch(); });

    _stop_button = std::make_unique<Button>(_root->get());
    _stop_button->setSize(72, 32);
    // 右下角，避開中央說話泡泡與底部 home 手勢帶
    _stop_button->align(LV_ALIGN_BOTTOM_RIGHT, -8, -12);
    _stop_button->label().setText("STOP");
    _stop_button->onClick().connect([this]() { handle_stop_touch(); });

    // home／status bar 在 setup_avatar() 之後建立
    _ui_ready = true;
}

void AppCompanion::destroy_ui()
{
    LvglLockGuard lock;
    view::destroy_home_indicator();
    view::destroy_status_bar();
    _stop_button.reset();
    _talk_button.reset();
    _status.reset();
    _root.reset();
    _ui_ready = false;
}

void AppCompanion::setup_avatar()
{
    LvglLockGuard lock;
    auto avatar = std::make_unique<avatar::DefaultAvatar>();
    // 掛在 _root：可把狀態／STOP raise 到臉之上；home 仍建在 screen
    avatar->init(_root ? _root->get() : lv_screen_active());
    if (auto* panel = avatar->getPanel()) {
        panel->removeFlag(LV_OBJ_FLAG_CLICKABLE);
    }
    GetStackChan().attachAvatar(std::move(avatar));
    GetStackChan().addModifier(std::make_unique<BreathModifier>());
    GetStackChan().addModifier(std::make_unique<BlinkModifier>());
    _avatar_ready = true;
}

void AppCompanion::raise_overlays()
{
    if (_status) {
        _status->moveForeground();
    }
    if (_talk_button) {
        _talk_button->moveForeground();
    }
    if (_stop_button) {
        _stop_button->moveForeground();
    }
}

void AppCompanion::teardown_avatar()
{
    LvglLockGuard lock;
    if (_idle_modifier_id >= 0) {
        GetStackChan().removeModifier(_idle_modifier_id);
        _idle_modifier_id = -1;
    }
    GetStackChan().clearModifiers();
    GetStackChan().resetAvatar();
    GetStackChan().motion().stop();
    GetStackChan().motion().goHome(200);
    _avatar_ready = false;
}

void AppCompanion::start_client()
{
    if (!_client) {
        _client = std::make_unique<CompanionClient>();
    }
    if (!_audio) {
        _audio = std::make_unique<AudioSession>(*_client);
    }
    const auto device_id = GetHAL().getFactoryMacString();
    // start() 內部會取消舊連線；不可在此同步 join，以免堵住 onRunning
    _client->start(_pi_ws_url, _pi_token, device_id);
    _last_link = _client->linkState();
}

void AppCompanion::handle_talk_touch()
{
    // 觸控 TALK：開始固定時長收音上行（需已連線；本機可先表達 LISTENING）
    if (!_client || _client->linkState() != LinkState::Online) {
        mclog::tagWarn(getAppInfo().name, "talk ignored: not online");
        return;
    }
    if (!_audio) {
        return;
    }
    {
        LvglLockGuard lock;
        Command listening;
        listening.type  = MsgType::StateSet;
        listening.state = "LISTENING";
        _executor.apply(listening);
        refresh_status_labels_locked();
    }
    _audio->startTalkCapture(3000);
}

void AppCompanion::handle_stop_touch()
{
    // 觸控 STOP：先立即停喇叭／收音，再停馬達，再通知 Pi（即使離線也必須能停）
    if (_audio) {
        _audio->stopAll("touch");
    }
    {
        LvglLockGuard lock;
        _executor.stopAll("touch");
        refresh_status_labels_locked();
    }
    if (_client) {
        _client->sendText(MakeDialogueCancelJson("", "touch"));
        _client->sendText(MakeStopJson("touch"));
        _client->sendText(MakeTouchJson("screen", "stop"));
    }
}

void AppCompanion::drain_audio_frames()
{
    if (!_client || !_audio) {
        return;
    }
    AudioFrame frame;
    for (int i = 0; i < 16 && _client->popAudioFrame(frame); ++i) {
        _audio->enqueuePlaybackFrame(std::move(frame));
    }
}

void AppCompanion::drain_commands_locked()
{
    if (!_client) {
        return;
    }
    Command cmd;
    // 限制單次處理數量，避免一次抽太多阻塞 UI（呼叫端已持 LVGL lock）
    bool need_status = false;
    for (int i = 0; i < 8 && _client->popCommand(cmd); ++i) {
        if (cmd.type == MsgType::HelloOk || cmd.type == MsgType::Heartbeat || cmd.type == MsgType::Ack) {
            continue;
        }
        if (cmd.type == MsgType::AudioBegin) {
            if (_audio) {
                _audio->beginPlayback(cmd.stream_id, cmd.sample_rate);
            }
            need_status = true;
            continue;
        }
        if (cmd.type == MsgType::AudioEnd) {
            if (_audio) {
                _audio->endPlayback(cmd.stream_id);
            }
            need_status = true;
            continue;
        }
        if (cmd.type == MsgType::Stop) {
            if (_audio) {
                _audio->stopAll("remote_stop");
            }
        }
        _executor.apply(cmd);
        need_status = true;
    }
    if (need_status) {
        refresh_status_labels_locked();
    }
}

void AppCompanion::refresh_status_labels_locked()
{
    if (!_status) {
        return;
    }
    const auto link = _client ? _client->linkState() : LinkState::Idle;
    char buf[192];
    // 兩行緊湊狀態，放在狀態列下方，不佔臉中央
    std::snprintf(buf, sizeof(buf), "Pi:%s %s hb:%u\n%s / %s", LinkStateLabel(link),
                  _executor.deviceState().c_str(),
                  _client ? static_cast<unsigned>(_client->missedHeartbeats()) : 0u,
                  _executor.currentAnimation().c_str(), _executor.currentExpression().c_str());
    _status->setText(buf);
}

void AppCompanion::update_offline_idle_locked()
{
    if (_last_link == LinkState::Offline || _last_link == LinkState::Connecting) {
        if (_idle_modifier_id < 0 && _avatar_ready) {
            _idle_modifier_id = GetStackChan().addModifier(std::make_unique<IdleMotionModifier>(6000, 12000));
        }
    } else if (_last_link == LinkState::Online) {
        if (_idle_modifier_id >= 0) {
            GetStackChan().removeModifier(_idle_modifier_id);
            _idle_modifier_id = -1;
        }
    }
}
