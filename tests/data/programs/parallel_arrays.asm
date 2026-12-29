// split_tables: three tables of eight read with one index in one loop are the columns of one
// array
BasicUpstart2(start)
start:  ldx #7
!:      lda xs,x
        sta $0340,x
        lda ys,x
        sta $0350,x
        lda speeds,x
        sta $0360,x
        dex
        bpl !-
        rts
xs:     .byte 24, 60, 91, 130, 177, 200, 222, 250
ys:     .byte 50, 61, 73, 99, 120, 141, 160, 229
speeds: .byte 1, 3, 2, 1, 4, 2, 3, 1
