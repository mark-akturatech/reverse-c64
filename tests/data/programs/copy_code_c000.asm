// copy_fill: 64 bytes of code are copied from the image to $C000 and run there, a buffer in the
// image is filled with zero, and an unrolled run of stores fills four colour cells
BasicUpstart2(start)
start:  ldx #0
copy:   lda payload,x
        sta $c000,x
        inx
        cpx #64
        bne copy
        lda #0
        ldx #31
clear:  sta buffer,x
        dex
        bpl clear
        lda #2
        sta $d800
        sta $d801
        sta $d802
        sta $d803
        jsr $c000
        rts
payload:
.pseudopc $c000 {
relocated:
        inc $d020
        ldy #3
again:  dey
        bne again
        rts
}
        .fill 64 - 9, $ea
buffer: .fill 32, $55
