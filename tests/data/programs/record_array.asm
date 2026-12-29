// split_tables: eight 6-byte records, each reached through a lo/hi table and read in a loop of
// six
BasicUpstart2(start)
.label p = $fb
start:  lda $02
        and #7
        tax
        jsr one
        rts
one:    lda rec_lo,x
        sta p
        lda rec_hi,x
        sta p+1
        ldy #5
!:      lda (p),y
        sta $0340,y
        dey
        bpl !-
        rts
rec_lo: .fill 8, <(recs + i * 6)
rec_hi: .fill 8, >(recs + i * 6)
recs:   .fill 48, <(i * i * 13 + i * 7 + 3)
