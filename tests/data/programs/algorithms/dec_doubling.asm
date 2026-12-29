// KB snippet maths/8-bit-binary-to-bcd-by-doubling-in-decimal-mode, converted to
// KickAssembler (lower case, label colons, an `rts` after it). Harness: the value and a call.
BasicUpstart2(start)
start:  lda #$c5
        sta BIN
        jsr BINBCD8
        rts
BINBCD8:	sed		// Switch to decimal mode
		lda #0		// Ensure the result is clear
		sta BCD+0
		sta BCD+1
		ldx #8		// The number of source bits

CNVBIT:		asl BIN		// Shift out one bit
		lda BCD+0	// And add into result
		adc BCD+0
		sta BCD+0
		lda BCD+1	// propagating any carry
		adc BCD+1
		sta BCD+1
		dex		// And repeat for next bit
		bne CNVBIT
		cld		// Back to binary
		rts
BIN:    .byte 0
BCD:    .byte 0, 0
