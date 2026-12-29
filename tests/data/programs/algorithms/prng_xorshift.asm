// KB snippet random-numbers/16-bit-xorshift-random-generator, converted to KickAssembler
// (lower case, label colons). Harness: the seed and a call.
.label rng_zp_low = $fb
.label rng_zp_high = $fc
BasicUpstart2(start)
start:  lda #$01
        sta rng_zp_low
        lda #$00
        sta rng_zp_high
        jsr random
        sta $0400
        rts
random: lda rng_zp_high
        lsr
        lda rng_zp_low
        ror
        eor rng_zp_high
        sta rng_zp_high // high part of x ^= x << 7 done
        ror             // A has now x >> 9 and high bit comes from low byte
        eor rng_zp_low
        sta rng_zp_low  // x ^= x >> 9 and the low part of x ^= x << 7 done
        eor rng_zp_high
        sta rng_zp_high // x ^= x << 8 done
        rts
