// state: two stores through a pointer no run can list. The first one's pointer has known high
// bits ($C000-$C3FF): it cannot land on the CPU port, and `$01` stays `$37` behind it. The
// second one's pointer is two timer bytes: it can land on `$00` and `$01`, so the port is the
// old value or the stored one behind it, and banking there is not known.
BasicUpstart2(start)
start:  lda $dc04
        sta $fb
        lda $dc05
        and #$03
        ora #$c0
        sta $fc
        ldy #$00
        lda #$11
        sta ($fb),y
near:   lda $dc04
        sta $fb
        lda $dc05
        sta $fc
        lda #$11
        sta ($fb),y
far:    inc $d020
        rts
