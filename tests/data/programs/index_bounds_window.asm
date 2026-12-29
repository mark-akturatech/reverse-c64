// state: an indexed store reaches only the cells its index can be. `STA buf,X` runs with X in
// 0..3, so `konst`, five bytes on, is never written and still reads as its image byte. Taken
// by the operand alone the store reached `buf` to `buf+255`, and A at `use` was unknown
BasicUpstart2(start)
start:  ldx #$03
loop:   lda #$00
        sta buf,x
        dex
        bpl loop
        lda konst
use:    sta $d020
        rts
buf:    .byte 1, 2, 3, 4
        .byte 9
konst:  .byte 7
