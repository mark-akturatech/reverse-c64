// loops: LDX #39 / STA $0400,X / DEX / BPL -> the store touches $0400-$0427
BasicUpstart2(start)
start:
        ldx #39
loop:   lda #$20
        sta $0400,x
        lda table,x
        sta $d800,x
        dex
        bpl loop
        rts
table:  .fill 40, i
        .byte $ea, $ea
