// code: `cell` is a variable the program writes ($79 or $89); a jump lands on it by mistake,
// so its image byte is no proven instruction. `tog` is patched between INX and DEX: one length,
// no control flow, so it stays proven code.
BasicUpstart2(start)
start:  lda $dc01
        and #$10
        beq set2
        lda #$79
        sta cell
        lda #$e8
        bne put
set2:   lda #$89
        sta cell
        lda #$ca
put:    sta tog
tog:    inx
        stx $d020
        lda $dc00
        and #$01
        bne done
        jmp cell
done:   rts
cell:    .byte $00, $00, $00, $00
