// kb-patterns: a keyboard matrix read: one column driven low on $DC00, the row read from
// $DC01 and tested for the space key. Known technique: keyboard (matrix scan).
BasicUpstart2(start)
start:  sei
        lda #$ff
        sta $dc02
        lda #$00
        sta $dc03
key:    lda #$7f
        sta $dc00
        lda $dc01
        and #$10
        bne key
        cli
        rts
