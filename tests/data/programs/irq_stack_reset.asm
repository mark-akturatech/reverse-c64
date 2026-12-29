// An interrupt handler whose first block resets the stack: it is a restart and an interrupt root.
// `only_here` runs from the interrupt only; `again` is another restart the interrupt jumps to, where
// the interrupt's walk ends and the main line starts again.
BasicUpstart2(start)
start:  sei
        lda #$7f
        sta $dc0d
        lda #$35
        sta $01
        lda #<irq
        sta $fffe
        lda #>irq
        sta $ffff
        lda #1
        sta $d01a
        cli
wait:   inc $0400
        jmp wait
irq:    ldx #$ff
        txs
        asl $d019
        jsr only_here
        lda $dc00
        and #$10
        beq again
        rti
only_here:
        inc $d020
        rts
again:  ldx #$ff
        txs
        cli
        jmp wait
