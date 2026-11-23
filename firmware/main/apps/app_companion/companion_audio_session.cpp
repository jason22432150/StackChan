/*
 * SPDX-FileCopyrightText: 2026 M5Stack Technology CO LTD
 *
 * SPDX-License-Identifier: MIT
 */
#include "companion_audio_session.h"
#include "companion_protocol.h"
#include <board.h>
#include <audio/audio_codec.h>
#include <hal/board/config.h>
#include <mooncake_log.h>
#include <esp_random.h>
#include <algorithm>
#include <cstring>
#include <vector>

namespace companion {
namespace {
constexpr std::string_view kTag = "CompanionAudio";
constexpr size_t kChunkFrames   = 480;  // 20ms @ 24kHz
constexpr size_t kMaxPlayQueue  = 64;
}  // namespace

AudioSession::AudioSession(CompanionClient& client) : _client(client) {}

AudioSession::~AudioSession()
{
    stopAll("dtor");
    releaseCodec();
}

void AudioSession::startTalkCapture(uint32_t duration_ms)
{
    if (_capture_task != nullptr) {
        mclog::tagWarn(kTag, "capture already running");
        return;
    }
    // 新回合：先停下行
    stopAll("new_talk");
    // 限制在正 int32 範圍，避免 JSON 端以 int 解析時變成 0
    const uint32_t stream_id = (static_cast<uint32_t>(esp_random()) & 0x7fffffffu) | 1u;
    const uint32_t gen       = _generation.fetch_add(1) + 1;
    _uplink_stream_id.store(stream_id);
    _state.store(AudioSessionState::Listening);

    struct Args {
        AudioSession* self;
        uint32_t duration_ms;
        uint32_t stream_id;
        uint32_t generation;
    };
    auto* args = new Args{this, duration_ms, stream_id, gen};
    if (xTaskCreate(
            [](void* p) {
                auto* a = static_cast<Args*>(p);
                a->self->capture_worker(a->duration_ms, a->stream_id, a->generation);
                a->self->_capture_task = nullptr;
                delete a;
                vTaskDelete(nullptr);
            },
            "comp_cap", 8192, args, 5, &_capture_task) != pdPASS) {
        delete args;
        _capture_task = nullptr;
        _state.store(AudioSessionState::Idle);
        mclog::tagError(kTag, "failed to start capture task");
    }
}

void AudioSession::capture_worker(uint32_t duration_ms, uint32_t stream_id, uint32_t generation)
{
    auto* codec = Board::GetInstance().GetAudioCodec();
    if (!codec) {
        mclog::tagError(kTag, "codec unavailable");
        _state.store(AudioSessionState::Idle);
        return;
    }

    const uint32_t sample_rate = AUDIO_INPUT_SAMPLE_RATE;
    _client.sendText(MakeWakeDetectedJson("touch"));
    _client.sendText(MakeAudioBeginJson(stream_id, sample_rate, 1, "dialogue"));

    codec->EnableInput(true);
    const size_t total_frames = static_cast<size_t>(sample_rate) * duration_ms / 1000;
    size_t captured           = 0;
    uint32_t seq              = 0;
    std::vector<int16_t> input_chunk;
    const size_t channels = std::max(codec->input_channels(), 1);

    while (captured < total_frames) {
        if (_generation.load() != generation) {
            break;
        }
        const size_t frames = std::min(kChunkFrames, total_frames - captured);
        input_chunk.resize(frames * channels);
        if (!codec->InputData(input_chunk)) {
            mclog::tagWarn(kTag, "InputData failed");
            break;
        }
        // 取第一聲道 mono
        std::vector<uint8_t> pcm(frames * sizeof(int16_t));
        auto* dst = reinterpret_cast<int16_t*>(pcm.data());
        for (size_t i = 0; i < frames; ++i) {
            dst[i] = input_chunk[i * channels];
        }
        AudioFrame frame;
        frame.stream_id = stream_id;
        frame.sequence  = seq++;
        frame.codec_id  = kAudioCodecPcm16;
        frame.payload   = std::move(pcm);
        std::vector<uint8_t> encoded;
        if (EncodeAudioFrame(frame, encoded)) {
            _client.sendBinary(encoded.data(), encoded.size());
        }
        captured += frames;
    }

    codec->EnableInput(false);
    // 中斷（generation 變更）仍送 audio.end，讓 Pi 能結束／取消上行回合
    const char* end_reason = (_generation.load() == generation) ? "capture_done" : "capture_aborted";
    _client.sendText(MakeAudioEndJson(stream_id, end_reason));
    if (_generation.load() == generation) {
        _state.store(AudioSessionState::Idle);
    }
}

void AudioSession::beginPlayback(uint32_t stream_id, uint32_t sample_rate)
{
    (void)sample_rate;  // Phase 2：裝置固定 24kHz；協商欄位先記錄於協定
    {
        std::lock_guard<std::mutex> lock(_play_mutex);
        _play_queue.clear();
    }
    _downlink_stream_id.store(stream_id);
    _stop_playback.store(false);
    _playback_active.store(true);
    _state.store(AudioSessionState::Playing);

    // 確保喇叭有可用音量（過低時才提高，避免「有播放無聲」）
    if (auto* codec = Board::GetInstance().GetAudioCodec()) {
        int vol = codec->output_volume();
        if (vol < 50) {
            vol = 70;
            codec->SetOutputVolume(vol);
        }
        mclog::tagInfo(kTag, "beginPlayback stream={} vol={}", stream_id, vol);
    }

    if (_playback_task == nullptr) {
        if (xTaskCreate(&AudioSession::playback_task_entry, "comp_play", 6144, this, 5, &_playback_task) != pdPASS) {
            _playback_task = nullptr;
            mclog::tagError(kTag, "failed to start playback task");
        }
    }
}

void AudioSession::enqueuePlaybackFrame(AudioFrame frame)
{
    if (_stop_playback.load()) {
        return;
    }
    const uint32_t expect = _downlink_stream_id.load();
    if (expect == 0 || frame.stream_id != expect) {
        mclog::tagWarn(kTag, "drop frame stream={} expect={}", frame.stream_id, expect);
        return;  // 尚未 begin、過期或 stream 不符
    }
    std::lock_guard<std::mutex> lock(_play_mutex);
    if (_play_queue.size() >= kMaxPlayQueue) {
        _play_queue.pop_front();
    }
    _play_queue.push_back(std::move(frame));
}

void AudioSession::endPlayback(uint32_t stream_id)
{
    if (stream_id != _downlink_stream_id.load()) {
        return;
    }
    // 讓播放佇列自然播完；若已 stop 則忽略
    _playback_active.store(false);
}

void AudioSession::stopAll(const char* reason)
{
    mclog::tagInfo(kTag, "stopAll: {}", reason);
    _generation.fetch_add(1);
    _stop_playback.store(true);
    _playback_active.store(false);
    {
        std::lock_guard<std::mutex> lock(_play_mutex);
        _play_queue.clear();
    }
    // 立即關閉輸出，遲到封包不續播
    if (auto* codec = Board::GetInstance().GetAudioCodec()) {
        codec->EnableOutput(false);
        codec->EnableInput(false);
    }
    if (_state.load() != AudioSessionState::Idle) {
        _state.store(AudioSessionState::Idle);
    }
}

void AudioSession::releaseCodec()
{
    stopAll("release");
    // 等待 capture／playback task 結束，避免 onClose 銷毀後 UAF
    for (int i = 0; i < 40 && _capture_task != nullptr; ++i) {
        vTaskDelay(pdMS_TO_TICKS(100));
    }
    for (int i = 0; i < 40 && _playback_task != nullptr; ++i) {
        vTaskDelay(pdMS_TO_TICKS(100));
    }
    if (_capture_task != nullptr || _playback_task != nullptr) {
        mclog::tagWarn(kTag, "audio task join timeout cap={} play={}",
                       _capture_task != nullptr, _playback_task != nullptr);
    }
}

void AudioSession::playback_task_entry(void* arg)
{
    static_cast<AudioSession*>(arg)->playback_worker();
}

void AudioSession::playback_worker()
{
    auto* codec = Board::GetInstance().GetAudioCodec();
    if (!codec) {
        _playback_task = nullptr;
        vTaskDelete(nullptr);
        return;
    }

    while (true) {
        if (_stop_playback.load()) {
            codec->EnableOutput(false);
            {
                std::lock_guard<std::mutex> lock(_play_mutex);
                _play_queue.clear();
            }
            // stopAll／releaseCodec：佇列已清且非進行中 begin → 結束 task
            if (!_playback_active.load()) {
                break;
            }
            vTaskDelay(pdMS_TO_TICKS(20));
            continue;
        }

        AudioFrame frame;
        bool has = false;
        {
            std::lock_guard<std::mutex> lock(_play_mutex);
            if (!_play_queue.empty()) {
                frame = std::move(_play_queue.front());
                _play_queue.pop_front();
                has = true;
            }
        }
        if (!has) {
            if (!_playback_active.load()) {
                // 佇列空且 end 已到 → 結束本輪
                codec->EnableOutput(false);
                if (_state.load() == AudioSessionState::Playing) {
                    _state.store(AudioSessionState::Idle);
                    _client.sendText(MakePlaybackDoneJson(_downlink_stream_id.load(), ""));
                }
                vTaskDelay(pdMS_TO_TICKS(20));
                // 保持 task 存活以服務下一輪 beginPlayback
                continue;
            }
            vTaskDelay(pdMS_TO_TICKS(10));
            continue;
        }

        if (_stop_playback.load() || frame.stream_id != _downlink_stream_id.load()) {
            continue;
        }

        codec->EnableOutput(true);
        const size_t samples = frame.payload.size() / sizeof(int16_t);
        std::vector<int16_t> out(samples);
        if (samples > 0) {
            std::memcpy(out.data(), frame.payload.data(), samples * sizeof(int16_t));
            codec->OutputData(out);
        }
    }

    _playback_task = nullptr;
    vTaskDelete(nullptr);
}

}  // namespace companion
