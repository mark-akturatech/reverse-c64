// proposals: one table that three loops read: the whole of it, and each half. The halves' own
// accessors make two objects; a merge citing the whole-table accessor joins them
BasicUpstart2(start)
start:  ldx #7
all:    lda tbl,x
        sta $fb
        dex
        bpl all
        ldx #3
lo:     lda tbl,x
        sta $fc
        dex
        bpl lo
        ldx #3
hi:     lda tbl+4,x
        sta $fd
        dex
        bpl hi
        rts
tbl:    .byte 1, 2, 3, 4, 5, 6, 7, 8
