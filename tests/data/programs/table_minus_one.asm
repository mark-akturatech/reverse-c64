// xrefs: LDA table-1,X with X in 1..8 touches table..table+7, not table-1
BasicUpstart2(start)
start:  ldx #8
loop:   lda table-1,x
        sta $0400,x
        dex
        bne loop
        rts
table:  .byte 1,2,3,4,5,6,7,8
