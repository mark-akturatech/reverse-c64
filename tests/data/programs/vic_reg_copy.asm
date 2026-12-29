// vic_layout: 47 initial VIC-II registers copied from a table to $D000; the table's byte for
// $D018 is $1C, so a layout with screen $0400 and charset $3000 holds, citing the copy
BasicUpstart2(start)
start:  ldx #46
loop:   lda table,x
        sta $d000,x
        dex
        bpl loop
        rts
table:  .fill 17, 0
        .byte $1b, $00, $00, $00, $00, $c8, $00, $1c
        .fill 22, 0
