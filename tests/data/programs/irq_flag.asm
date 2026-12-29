// irq feedback: the handler stores #1 to `frame_done`, mainline clears it and waits: the load
// in the wait loop is {$00,$01} (the tracked value joined with what the handler writes), so
// neither branch edge is infeasible
BasicUpstart2(start)
start:  sei
        lda #<irq
        sta $0314
        lda #>irq
        sta $0315
        cli
main:   lda #0
        sta frame_done
wait:   lda frame_done
        beq wait
        inc $d020
        jmp main
irq:    lda #1
        sta frame_done
        jmp $ea31
frame_done: .byte 0
