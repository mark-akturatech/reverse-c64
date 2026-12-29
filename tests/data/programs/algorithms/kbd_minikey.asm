// KB snippet keyboard-matrix/scan-the-keyboard-matrix-for-a-single-key, converted to
// KickAssembler (`//` comments). It finds the one pressed key by walking the rows with a
// patched mask, so it is a scan. Harness: a call, the key stored, and `columntab`.
BasicUpstart2(start)
start:  jsr minikey
        bcc none
        sta key
none:   rts
minikey:
	lda #$0
	sta $dc03	// port b ddr (input)
	lda #$ff
	sta $dc02	// port a ddr (output)

	lda #$00
	sta $dc00	// port a
	lda $dc01       // port b
	cmp #$ff
	beq nokey
	// got column
	tay

	lda #$7f
	sta nokey2+1
	ldx #8
nokey2:
	lda #0
	sta $dc00	// port a

	sec
	ror nokey2+1
	dex
	bmi nokey

	lda $dc01       // port b
	cmp #$ff
	beq nokey2

	// got row in X
	txa
	ora columntab,y

	sec
	rts

nokey:
	clc
	rts
key:        .byte 0
columntab:  .fill 256, 0
