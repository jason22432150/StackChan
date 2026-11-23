/*
 * SPDX-FileCopyrightText: 2026 M5Stack Technology CO LTD
 *
 * SPDX-License-Identifier: MIT
 */
#include "companion_audio_frames.h"
#include <cstring>

namespace companion {
namespace {

void WriteBe32(uint8_t* dst, uint32_t value)
{
    dst[0] = static_cast<uint8_t>((value >> 24) & 0xff);
    dst[1] = static_cast<uint8_t>((value >> 16) & 0xff);
    dst[2] = static_cast<uint8_t>((value >> 8) & 0xff);
    dst[3] = static_cast<uint8_t>(value & 0xff);
}

uint32_t ReadBe32(const uint8_t* src)
{
    return (static_cast<uint32_t>(src[0]) << 24) | (static_cast<uint32_t>(src[1]) << 16) |
           (static_cast<uint32_t>(src[2]) << 8) | static_cast<uint32_t>(src[3]);
}

}  // namespace

bool EncodeAudioFrame(const AudioFrame& frame, std::vector<uint8_t>& out)
{
    if (frame.payload.size() > kMaxAudioPayload || frame.codec_id != kAudioCodecPcm16) {
        return false;
    }
    out.resize(kAudioHeaderSize + frame.payload.size());
    out[0] = 'S';
    out[1] = 'C';
    out[2] = 'A';
    out[3] = '1';
    out[4] = 1;  // version
    out[5] = frame.codec_id;
    out[6] = 0;
    out[7] = 0;
    WriteBe32(&out[8], frame.stream_id);
    WriteBe32(&out[12], frame.sequence);
    if (!frame.payload.empty()) {
        std::memcpy(out.data() + kAudioHeaderSize, frame.payload.data(), frame.payload.size());
    }
    return true;
}

std::optional<AudioFrame> DecodeAudioFrame(const uint8_t* data, size_t len)
{
    if (data == nullptr || len < kAudioHeaderSize) {
        return std::nullopt;
    }
    if (!(data[0] == 'S' && data[1] == 'C' && data[2] == 'A' && data[3] == '1')) {
        return std::nullopt;
    }
    if (data[4] != 1 || data[5] != kAudioCodecPcm16) {
        return std::nullopt;
    }
    const size_t payload_len = len - kAudioHeaderSize;
    if (payload_len > kMaxAudioPayload) {
        return std::nullopt;
    }
    AudioFrame frame;
    frame.stream_id = ReadBe32(data + 8);
    frame.sequence  = ReadBe32(data + 12);
    frame.codec_id  = data[5];
    frame.payload.assign(data + kAudioHeaderSize, data + len);
    return frame;
}

}  // namespace companion
