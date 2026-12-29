// trace: a routine reached only through a jump nothing in the program sets, and an overlap
// (the branch target `odd` lies inside the instruction the fall through executes at `over`)
BasicUpstart2(start)
start:  lda $dc01
        lsr
        bcc odd
over:   .byte $ad          // LDA $01A9 when the fall through runs
odd:    lda #$01
        sta $d020
        jsr proven
        jmp ($00fb)
proven: ldy #$04
fetch:  lda hidden,y       // (the routine's own bytes read as a table)
        sta $0400,y
        dey
        bpl fetch
        rts
hidden: ldx #$07
again:  stx $d020
        dex
        bne again
        rts
