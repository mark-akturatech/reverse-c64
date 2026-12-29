// resolve: entry 5 of an accessor-proven table points back into the table itself, so code and
// data claim the same bytes; proven code wins, the table is parked with a contradiction
BasicUpstart2(start)
start:  lda $dc01
        and #7
        cmp #6
        bcs out
        tax
        lda lo,x
        sta $fb
        lda hi,x
        sta $fc
        jmp ($fb)
out:    rts
h0:     rts
lo:     .byte <h0, <h0, <h0, <h0, <h0, <(lo+5)
hi:     .byte >h0, >h0, >h0, >h0, >h0, >(lo+5)
        .byte $60
