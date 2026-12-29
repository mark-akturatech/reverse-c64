// contexts: one print routine called under $01 = $36 from one site and $35 from another, and a
// helper it calls. Depth 2 keeps the helper's two contexts apart (each names its call site and
// the caller's); depth 1 joins them; depth 0 joins everything.
BasicUpstart2(start)
start:  lda #$36
        sta $01
        jsr show
        lda #$35
        sta $01
        jsr show
        lda #$37
        sta $01
        rts
show:   lda $01
        sta $0400
        jsr inner
        rts
inner:  lda $01
        sta $0401
        rts
