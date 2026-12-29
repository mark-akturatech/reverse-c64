// vector_tracking: one setter stores the IRQ vector from A and X for two callers. The mainline
// installs `top`, `top` installs `bottom`, `bottom` installs `top` again. The setter's stores see
// two low bytes and two high bytes; only the pairs of each caller are words (`top`, `bottom`),
// never the low byte of one with the high byte of the other. The handlers lie in two pages so a
// crossed word would differ from both
BasicUpstart2(start)
start:  sei
        lda #$7f
        sta $dc0d
        lda #<top
        ldx #>top
        jsr setirq
        lda #$01
        sta $d01a
        cli
        rts
setirq: sta $0314
        stx $0315
        rts
top:    inc $d020
        lda #<bottom
        ldx #>bottom
        jsr setirq
        asl $d019
        jmp $ea81
        .fill 256, 0
bottom: dec $d020
        lda #<top
        ldx #>top
        jsr setirq
        asl $d019
        jmp $ea31
