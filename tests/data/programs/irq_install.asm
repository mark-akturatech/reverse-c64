// vector_tracking: an IRQ handler installed at $0314: a handler root and an entry
BasicUpstart2(start)
start:  sei
        lda #<irq
        sta $0314
        lda #>irq
        sta $0315
        cli
        rts
irq:    inc $d020
        jmp $ea31
