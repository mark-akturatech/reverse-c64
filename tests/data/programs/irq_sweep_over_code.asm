// irq model: an interrupt handler's indexed store with an unknown index does not make the
// program's own instructions cells "an interrupt may have written". By its operand alone
// `STA buf,Y` reaches the operand of the `JMP` at `loop`, which is then read through the state;
// read as whatever the handler left there, the jump goes nowhere and `next` is never reached
BasicUpstart2(start)
buf:    .fill 8, 0
start:  sei
        lda #<irq
        sta $0314
        lda #>irq
        sta $0315
        cli
loop:   jmp next
        .byte 0, 0
next:   inc $d020
        jmp loop
irq:    ldy $dc04
        lda #$00
        sta buf,y
        jmp $ea31
