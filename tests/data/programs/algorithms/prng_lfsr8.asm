// KB snippet random-numbers/8-bit-galois-lfsr-pseudo-random-generator, converted to
// KickAssembler. Harness: two calls.
BasicUpstart2(start)
start:  jsr prng8
        jsr prng8
        sta $0400
        rts
prng8:
    lsr rand
    lda rand
    bcc skip
    // $30 = 1..63, see table above
    eor #$30
    sta rand
skip:
    rts

rand:
    // seed mustn't be zero!
    .byte $01
