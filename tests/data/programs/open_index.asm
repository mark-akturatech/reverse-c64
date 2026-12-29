// An index loop whose end is another cell's value: no note says where it stops.
BasicUpstart2(start)
start:  ldx #0
next:   lda table,x
        sta $0400,x
        inx
        cpx $0427               // (nobody knows it)
        bne next
        rts
table:  .fill 16, i
