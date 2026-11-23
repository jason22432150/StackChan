/*
 * SPDX-FileCopyrightText: 2026 M5Stack Technology CO LTD
 *
 * SPDX-License-Identifier: MIT
 */
#pragma once
#include "companion_audio_frames.h"
#include "companion_client.h"
#include <atomic>
#include <cstdint>
#include <deque>
#include <mutex>
#include <vector>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>

namespace companion {

enum class AudioSessionState {
    Idle,
    Listening,
    Playing,
};

/**
 * @brief Companion 音訊會話：觸控收音上行、TTS 下行播放、觸控立即停止。
 *
 * - 使用 Board::GetAudioCodec()；onClose 必須 stopAll 釋放 Codec
 * - 錄音／播放在背景 task，不阻塞 LVGL
 * - 取消後丟棄遲到下行影格（generation 檢查）
 */
class AudioSession {
public:
    explicit AudioSession(CompanionClient& client);
    ~AudioSession();

    void startTalkCapture(uint32_t duration_ms = 3000);
    void enqueuePlaybackFrame(AudioFrame frame);
    void beginPlayback(uint32_t stream_id, uint32_t sample_rate);
    void endPlayback(uint32_t stream_id);
    void stopAll(const char* reason);
    void releaseCodec();

    AudioSessionState state() const
    {
        return _state.load();
    }
    uint32_t activeTurnStreamId() const
    {
        return _uplink_stream_id.load();
    }

private:
    static void playback_task_entry(void* arg);
    void capture_worker(uint32_t duration_ms, uint32_t stream_id, uint32_t generation);
    void playback_worker();

    CompanionClient& _client;
    std::atomic<AudioSessionState> _state{AudioSessionState::Idle};
    std::atomic<uint32_t> _generation{0};
    std::atomic<uint32_t> _uplink_stream_id{0};
    std::atomic<uint32_t> _downlink_stream_id{0};
    std::atomic<bool> _playback_active{false};
    std::atomic<bool> _stop_playback{false};

    std::mutex _play_mutex;
    std::deque<AudioFrame> _play_queue;
    TaskHandle_t _capture_task  = nullptr;
    TaskHandle_t _playback_task = nullptr;
};

}  // namespace companion
