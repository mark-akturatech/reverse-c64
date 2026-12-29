// pointers: the high byte is loaded first into Y, the low byte into A, then stored in the other
// order; the pair is a pointer only because LDA ($FB),Y uses it. A second pair is installed as
// the IRQ vector.
BasicUpstart2(start)
start:  ldy #>message
        lda #<message
        sta $fb
        sty $fc
        ldy #0
loop:   lda ($fb),y
        beq done
        sta $0400,y
        iny
        bne loop
done:   sei
        lda #<irq
        ldx #>irq
        sta $0314
        stx $0315
        cli
        rts
irq:    inc $d020
        jmp $ea31
        .byte 0
message: .text "pointer"
        .byte 0
