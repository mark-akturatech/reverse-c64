// signatures: a small "player" nothing calls: a jump table (init, play) and two routines. The
// test signature table names it and declares both entries
BasicUpstart2(start)
start:  jsr player+3
        rts
        * = $1000
player: jmp init
        jmp play
init:   lda #0
        sta $d418
        rts
        .byte 1, 2, 3
play:   inc $d020
        lda #$0f
        sta $d418
        rts
