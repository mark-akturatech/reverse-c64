// run profile: a title that waits for F7 through the KERNAL key code at $C5 and flashes the
// background on RUN/STOP through STOP ($FFE1), then a game loop that steps the border colour
BasicUpstart2(start)
start:  cli
title:  jsr $ffe1
        bne nostop
        inc $d021
nostop: lda $c5
        cmp #$40
        beq title
        cmp #$03
        bne title
game:   inc $d020
        jmp game
