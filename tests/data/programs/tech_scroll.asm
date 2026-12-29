// kb-patterns: a one-row text scroller: the fine scroll in $D016 (38 columns) stepped down each
// frame after a raster wait, and the row shifted one character when it wraps.
// Known technique: smooth-scrolling.
BasicUpstart2(start)
start:  lda $d016
        and #$f7
        sta $d016
frame:  lda #$fa
wait:   cmp $d012
        bne wait
        dec fine
        lda fine
        and #$07
        sta fine
        lda $d016
        and #$f8
        ora fine
        sta $d016
        lda fine
        cmp #$07
        bne frame
        ldx #$00
shift:  lda $0401,x
        sta $0400,x
        inx
        cpx #$27
        bne shift
        jmp frame
fine:   .byte $07
