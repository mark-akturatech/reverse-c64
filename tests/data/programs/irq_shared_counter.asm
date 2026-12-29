// state: an IRQ handler increments a counter the main loop reads: the mainline value is unknown
BasicUpstart2(start)
start:  sei
        lda #<irq
        sta $0314
        lda #>irq
        sta $0315
        lda #0
        sta ticks
        cli
wait:   lda ticks
        cmp #50
        bne wait
        rts
irq:    inc ticks
        jmp $ea31
ticks:  .byte 0
