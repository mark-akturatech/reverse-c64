// run profile: a title loop that waits for SPACE on the keyboard matrix (column 7 driven low
// through $DC00, row 4 read at $DC01), then a game loop that steps the border colour
BasicUpstart2(start)
start:  sei
        lda #$ff
        sta $dc02
        lda #$00
        sta $dc03
title:  lda #$7f
        sta $dc00
        lda $dc01
        and #$10
        bne title
game:   inc $d020
        jmp game
