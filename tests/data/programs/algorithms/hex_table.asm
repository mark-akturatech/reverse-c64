// KB snippet text-output/byte-to-hex-digits-written-into-memory-via-a-lookup-table, converted
// to KickAssembler (the table's text in ASCII). Harness: the value and the screen address.
BasicUpstart2(start)
start:  lda #$a7
        ldx #>$0400
        ldy #<$0400
        jsr OUTHEX
        rts
OUTHEX:
    sty $fb
    stx $fc
    ldy #$00
    pha
    lsr
    lsr
    lsr
    lsr
    tax
    lda tab,x
    sta ($fb),y
    iny
    pla
    and #$0f
    tax
    lda tab,x
    sta ($fb),y
    rts

.encoding "ascii"
tab:
    .text "0123456789abcdef"
