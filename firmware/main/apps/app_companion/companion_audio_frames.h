/*
 * SPDX-FileCopyrightText: 2026 M5Stack Technology CO LTD
 *
 * SPDX-License-Identifier: MIT
 */
#pragma once
#include <cstdint>
#include <optional>
#include <vector>

namespace companion {

constexpr uint8_t kAudioCodecPcm16 = 1;
constexpr size_t kAudioHeaderSize  = 16;
constexpr size_t kMaxAudioPayload  = 8 * 1024;

struct AudioFrame {
    uint32_t stream_id = 0;
    uint32_t sequence  = 0;
    uint8_t codec_id   = kAudioCodecPcm16;
    std::vector<uint8_t> payload;
};

bool EncodeAudioFrame(const AudioFrame& frame, std::vector<uint8_t>& out);
std::optional<AudioFrame> DecodeAudioFrame(const uint8_t* data, size_t len);

}  // namespace companion
