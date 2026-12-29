// irq_model: the handler saves $FB on the stack, uses it and restores it before it returns:
// $FB is not an interrupt-written cell, `ticks` (INC) is, with an unknown value
BasicUpstart2(start)
start:  sei
        lda #<irq
        sta $0314
        lda #>irq
        sta $0315
        cli
        lda #$12
        sta $fb
loop:   lda $fb
        sta $d020
        lda ticks
        sta $d021
        jmp loop
irq:    lda $fb
        pha
        lda #$00
        sta $fb
        inc ticks
        pla
        sta $fb
        jmp $ea31
ticks:  .byte 0
