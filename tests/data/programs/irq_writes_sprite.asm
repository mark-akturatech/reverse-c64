// state: the IRQ handler moves sprite 0; mainline reads $D000 with interrupts on, so the value
// it stored before is stale and both arms of the BEQ run
BasicUpstart2(start)
start:  sei
        lda #<irq
        sta $0314
        lda #>irq
        sta $0315
        lda #$00
        sta $d000
        cli
loop:   lda $d000
        cmp #$40
        beq hit
        jmp loop
hit:    inc $d020
        jmp loop
irq:    inc $d000
        jmp $ea31
