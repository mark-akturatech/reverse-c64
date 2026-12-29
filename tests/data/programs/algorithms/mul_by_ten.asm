// KB snippet maths/multiply-a-by-10-using-shifts, converted to KickAssembler (an `rts` after
// it): a multiply by a constant, not a multiply (near miss). Harness: the call.
BasicUpstart2(start)
start:  lda #$07
        jsr times10
        sta $0400
        rts
times10:
    asl      // Multiply A with 2
    sta $2   // Store A * 2 for later
    asl      // Multiply A with 4
    asl      // Multiply A with 8
    adc $2   // Add A * 8 + A * 2
    rts
