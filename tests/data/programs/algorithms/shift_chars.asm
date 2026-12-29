// KB snippet charsets/shift-four-chars-left-as-one-wide-block, converted to KickAssembler
// (label colons): a plain shift through cell pairs, no exclusive-or (near miss for prng and
// checksum). Harness: a call and the four characters.
BasicUpstart2(start)
start:  jsr shift
        rts
shift:
		ldx #$00
loop1:		lda charB,x		// bit7 charB -> carry
		asl
		rol charA,x		// carry -> bit0 charA
		rol charB,x		// bit7 charA -> bit0 charB
		lda charC,x		// same here with C and D
		asl
		rol charD,x
		rol charC,x
		inx
		cpx #$08
		bne loop1
		rts
charA:  .fill 8, $81
charB:  .fill 8, $42
charC:  .fill 8, $24
charD:  .fill 8, $18
