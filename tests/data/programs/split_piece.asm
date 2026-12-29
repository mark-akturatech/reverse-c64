// resolve and splitter pieces: four sprite shapes the VIC fetches ($2000-$20FF, pointers $80-$83)
// form one sprite region; a word table names two runs of it (frames 0-1 and frames 2-3). A
// derived `piece.sprites` claim at the second run must cut the region in two objects of kind
// `sprites`; an inferred one must not
BasicUpstart2(start)
start:  lda #$0f
        sta $d015
        ldx #3
s1:     lda ptrs,x
        sta $07f8,x
        dex
        bpl s1
        rts
ptrs:   .byte $80, $81, $82, $83
runs:   .word shapes, shapes + 128
        .align $100
        .fill $2000 - *, 0
shapes: .for (var f = 0; f < 4; f++) {
            .for (var row = 0; row < 21; row++) .byte row + f, (row * 37) & $7e | $18, f
            .byte 0
        }
