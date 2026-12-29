// islands: a routine nothing calls that updates the program's own score cell and border; and
// bytes that only look like code (text) next to it
BasicUpstart2(start)
start:  lda #0
        sta score
        sta $d020
        inc score
        rts
unused: lda score          // never called: an island with shared cells
        clc
        adc #10
        sta score
        lda #2
        sta $d020
        rts
msg:    .text "game over"
        .byte 0
score:  .byte 0
