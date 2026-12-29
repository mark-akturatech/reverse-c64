// vic_layout: $D018 from a table under an index nothing bounds: the layout's screen and charset
// are unknown, it supports no sink, the bank stays selected, and the store is an open question
BasicUpstart2(start)
start:  ldx $dc01
        lda table,x
        sta $d018
        rts
table:  .byte $15, $18, $1a
