// island_refs: an unreached routine whose start-1 is stored in an unindexed table, one reached
// only through split immediates stored to an unused vector, and one nothing references
BasicUpstart2(start)
start:  lda #<handler
        sta $fd
        lda #>handler
        sta $fe
        lda #1
        sta flag
        rts
handler:                    // never called: referenced by the split immediates above
        lda flag
        sta $d021
        inc flag
        rts
tabled: lda flag            // never called: start-1 sits in the table below
        eor #1
        sta flag
        lda #0
        sta $d020
        rts
lonely: ldy #4              // nothing refers to it and it uses no program cell
        lda #3
        sta $c000,y
        dey
        bne lonely+2
        rts
table:  .word tabled - 1, 0
        .byte 0, 0, 0, 0, 0, 0, 0, 0
flag:   .byte 0
