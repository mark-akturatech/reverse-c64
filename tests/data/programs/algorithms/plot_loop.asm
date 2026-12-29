// KB snippet bitmap-graphics/hires-pixel-plot-with-lookup-tables, converted to KickAssembler
// (label colons), called by a counted loop: one pixel a pass, no error accumulator (near miss
// for line_draw). Harness: the loop and the tables the excerpt reads.
BasicUpstart2(start)
start:  ldx #0
loop:   ldy #100
        jsr Plott
        inx
        cpx #200
        bne loop
        rts
Plott:
    lda Y_Table_Hi,y
    sta $fc
    lda Y_Table_lo,y
    sta $fb

    ldy X_Table,x
    lda BitMask,x
    ora ($fb),y
    sta ($fb),y
    rts
Y_Table_Hi: .fill 200, >($2000 + floor(i / 8) * 320 + (i & 7))
Y_Table_lo: .fill 200, <($2000 + floor(i / 8) * 320 + (i & 7))
X_Table:    .fill 256, floor(i / 8) * 8
BitMask:    .fill 256, $80 >> (i & 7)
