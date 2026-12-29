// sandbox: `show` is called with $01 either $35 or $37; a run starts from the lowest member
// unless the command line sets it
BasicUpstart2(start)
start:  lda $dc01
        beq go
        lda #$35
        sta $01
go:     jsr show
        lda #$37
        sta $01
        rts
show:   lda $01
        sta seen
        rts
seen:   .byte 0
