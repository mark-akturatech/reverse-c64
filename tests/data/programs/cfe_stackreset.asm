// `reset` pulls its return address, sets a new stack (LDX #$F8 / TXS), pushes the address back
// and returns: the call comes back to its caller, whose own frame is gone.
BasicUpstart2(start)
start:  jsr reset
        inc $d020
        jmp start
reset:  pla
        tay
        pla
        ldx #$f8
        txs
        pha
        tya
        pha
        lda #0
        sta $fb
        rts
