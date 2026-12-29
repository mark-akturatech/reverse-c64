// KB snippet 6502-instructions/16-bit-unsigned-shift-subtract-division, converted to
// KickAssembler (label colons). `result` is the dividend's low byte (the quotient is built in
// place, as the snippet's notes say). Harness: the operands and the call.
.label dividend = $f0
.label divisor = $f2
.label remainder = $f4
.label result = dividend
BasicUpstart2(start)
start:  lda #$34
        sta dividend
        lda #$12
        sta dividend+1
        lda #$07
        sta divisor
        lda #$00
        sta divisor+1
        jsr divide
        rts
divide:	lda #0	        // preset remainder to 0
	sta remainder
	sta remainder+1
	ldx #16	        // repeat for each bit: ...

divloop:	asl dividend	// dividend lb & hb*2, msb -> Carry
	rol dividend+1
	rol remainder	// remainder lb & hb * 2 + msb from carry
	rol remainder+1
	lda remainder
	sec
	sbc divisor	// substract divisor to see if it fits in
	tay	        // lb result -> Y, for we may need it later
	lda remainder+1
	sbc divisor+1
	bcc skip	// if carry=0 then divisor didn't fit in yet

	sta remainder+1	// else save substraction result as new remainder,
	sty remainder
	inc result	// and INCrement result cause divisor fit in 1 times

skip:	dex
	bne divloop
	rts
