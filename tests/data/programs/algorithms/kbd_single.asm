// KB snippet keyboard-matrix/single-key-test-with-joystick-check-and-history, converted to
// KickAssembler (label colons, `!+`/`!:`; near miss for keyboard_scan: one column selected
// from a table, read twice). Harness: a call with a key number, the history cell and the two
// tables the excerpt lists.
BasicUpstart2(start)
start:  lda #$3c
        jsr keytest
        rts
keytest:
	pha
	lsr
	lsr
	lsr
	tay
	lda row,y
	sta $dc00
	pla
	and #$07
	tay
	lda $dc01
	and column,y
	bne nokey
	lda #$ff		// key is checked 2nd time, to be sure of
	sta $dc00		// joy #1 and #2 are not interfering
	lda $dc01
	and column,y
	beq nokey

	cmp histv		// history value ?
	bne !+
	clc		        // case #3, key is held down. keep history & set C=0
	bcc backy

nokey:	asl			// case #1, no keypress, update history value 2x & set C=0
	clc
	.byte $24
!:	sec			// case #2, key pressed&released. update history & set C=1
	sta histv

backy:
	lda #$ff
	sta $dc00		// set default value
	lda #$7f
	sta $dc01		// set default value
	rts
row:	.byte $fe,$fd,$fb,$f7,$ef,$df,$bf,$7f
column:	.byte $01,$02,$04,$08,$10,$20,$40,$80
histv:  .byte 0
