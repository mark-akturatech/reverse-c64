// snapshot: a store through a pointer that counts up for ever reaches the CPU port, so the
// banking is unknown and the stale RAM word at $FFFA is a possible NMI vector (inferred). It
// points at the operand of a proven `LDX #$A9`: from there the bytes read `LDA #$A0 / RTI`, a
// "handler" that changes A. No interrupt enters inside a proven instruction, so it is no
// handler and A and X stay known at `show`
* = $8000
start:  lda #7
mid:    ldx #$a9
        ldy #$40
show:   sta $0400
        stx $0401
        ldy #0
fill:   lda $dc04         // a timer: any value
        sta ($fb),y
        inc $fb
        bne fill
        inc $fc
        jmp fill
* = $fffa
        .word mid+1
