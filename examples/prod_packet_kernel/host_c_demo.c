#include "packet_kernel.h"

#include <assert.h>
#include <stdint.h>
#include <stdio.h>

int main(void) {
    const uint32_t seed = 42u;

    // 1. Build and validate a well-formed packet header.
    PacketHeader hdr = packet_build_header(1u, 256u, seed);
    assert(hdr.magic == 0x464D5831u);
    assert(hdr.version == 1u);
    assert(hdr.payload_len == 256u);
    assert(hdr.checksum == packet_fnv_checksum(hdr.magic, hdr.version, hdr.payload_len, seed));
    assert(packet_validate_header(hdr, seed) == PacketStatus_Ok);

    // 2. Mutate payload length in place via C23 `restrict` pointer and re-validate.
    assert(packet_bump_len(&hdr, 128u, seed) == PacketStatus_Ok);
    assert(hdr.payload_len == 384u);
    assert(hdr.checksum == packet_fnv_checksum(hdr.magic, hdr.version, hdr.payload_len, seed));
    assert(packet_validate_header(hdr, seed) == PacketStatus_Ok);

    // 3. Reject corrupted magic.
    PacketHeader bad_magic = hdr;
    bad_magic.magic ^= 0x000000FFu;
    assert(packet_validate_header(bad_magic, seed) == PacketStatus_BadMagic);

    // 4. Reject unsupported protocol version.
    PacketHeader bad_version = packet_build_header(99u, 64u, seed);
    assert(packet_validate_header(bad_version, seed) == PacketStatus_BadVersion);

    // 5. Reject tampered checksum.
    PacketHeader bad_checksum = hdr;
    bad_checksum.checksum ^= 1u;
    assert(packet_validate_header(bad_checksum, seed) == PacketStatus_BadChecksum);

    // 6. Reject oversized payload (both direct validation and in-place bump).
    PacketHeader oversized = packet_build_header(2u, 70000u, seed);
    assert(packet_validate_header(oversized, seed) == PacketStatus_PayloadTooLarge);

    const uint32_t prev_len = hdr.payload_len;
    const uint32_t prev_csum = hdr.checksum;
    assert(packet_bump_len(&hdr, 65500u, seed) == PacketStatus_PayloadTooLarge);
    assert(hdr.payload_len == prev_len);
    assert(hdr.checksum == prev_csum);

    printf(
        "C23 host OK: magic=0x%08X version=%u payload_len=%u checksum=0x%08X\n",
        hdr.magic,
        hdr.version,
        hdr.payload_len,
        hdr.checksum
    );
    return 0;
}
