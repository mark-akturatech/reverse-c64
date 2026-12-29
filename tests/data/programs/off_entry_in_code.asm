// accessors (offset tables): the table's index has no bound, so its extent is a fallback that
// runs on into a word naming code. That entry starts no extent
BasicUpstart2(start)
.label p = $fb
start:  lda $02
        asl
        tay
        lda tbl,y
        sta p
        lda tbl+1,y
        sta p+1
        ldy #0
c1:     lda (p),y
        sta $0400,y
        iny
        cpy #16
        bne c1
        rts
tbl:    .word d1, d2
        .word start
d1:     .fill 16, i + 1
d2:     .fill 16, 255 - i
