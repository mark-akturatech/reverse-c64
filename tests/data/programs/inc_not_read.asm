// xrefs: INC is a modify, not a read
BasicUpstart2(start)
start:  inc cell
        lda other
        rts
cell:   .byte 0
other:  .byte 0
