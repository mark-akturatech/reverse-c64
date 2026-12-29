// KB snippet sid-random/random-value-from-sid-voice-3-noise, converted to KickAssembler
// (a routine label, an `rts` after it). Harness: a call.
BasicUpstart2(start)
start:  jsr rnd
        lda $4c
        sta $0400
        rts
rnd:
        lda #$80
        sta $028a
        sta $d412
        sta $d40f
        lda $d41b
        and #$03
        clc
        adc #$01
        sta $4c
        rts
