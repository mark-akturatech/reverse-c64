// vector_tracking: a six-entry jump table read with an index from a CMP-bounded value, an RTS
// dispatch through two byte tables, and a routine found only through the table (data makes code
// makes data: the handlers read their own tables)
BasicUpstart2(start)
start:  lda $dc00
        and #7
        cmp #6
        bcs out
        tax
        lda lo,x
        sta $fb
        lda hi,x
        sta $fc
        jmp ($fb)
out:    ldx #2
        lda rhi,x
        pha
        lda rlo,x
        pha
        rts
h0:     lda t0
        sta $d020
        rts
h1:     inc $d020
        rts
h2:     dec $d020
        rts
h3:     lda #3
        sta $d021
        rts
h4:     lda #4
        sta $d021
        rts
h5:     ldx #2
h5l:    lda t5,x
        sta $0400,x
        dex
        bpl h5l
        rts
r0:     lda #0
        rts
r1:     lda #1
        rts
r2:     lda #2
        rts
lo:     .byte <h0, <h1, <h2, <h3, <h4, <h5
hi:     .byte >h0, >h1, >h2, >h3, >h4, >h5
rlo:    .byte <(r0-1), <(r1-1), <(r2-1)
rhi:    .byte >(r0-1), >(r1-1), >(r2-1)
t0:     .byte 7
t5:     .byte 1, 2, 3
