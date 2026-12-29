// proposals: a table one bounded loop reads whole, and one absolute load of its third byte; a
// split at that byte has a citation but must not cut the accessor-proven extent
BasicUpstart2(start)
start:  ldx #3
loop:   lda tbl,x
        sta $fb
        dex
        bpl loop
cut:    lda tbl+2
        rts
tbl:    .byte 1, 2, 3, 4
