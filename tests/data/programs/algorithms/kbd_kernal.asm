// KB snippet keyboard-matrix/keyboard-matrix-scan-loop (the KERNAL's SCNKEY), converted to
// KickAssembler (label colons, `colm`/`rows` the CIA 1 ports as its notes say). Harness: the
// cells and labels the excerpt names (`scnout`, `rpt10` and the end of `rekey` an RTS, `keylog`
// a vector to `rekey`, `mode1` a key table) and a call.
BasicUpstart2(start)
.label colm = $dc00
.label rows = $dc01
.label keytab = $f5
start:  jsr scnkey
        rts
scnkey:	lda #$00
	sta shflag
	ldy #64         // last key index
	sty sfdx        // null key found
	sta colm        // raise all lines
	ldx rows        // check for a key down
	cpx #$ff        // no keys down?
	beq scnout      // branch if none
	tay             // .a=0 ldy #0
	lda #<mode1
	sta keytab
	lda #>mode1
	sta keytab+1
	lda #$fe        // start with 1st column
	sta colm
scn20:	ldx #8          // 8 row keyboard
	pha             // save column output info
scn22:	lda rows
	cmp rows        // debounce keyboard
	bne scn22
scn30:	lsr           // look for key down
	bcs ckit        // none
	pha
	lda (keytab),y  // get char code
	cmp #$05
	bcs spck2       // if not special key go on
	cmp #$03        // could it be a stop key?
	beq spck2       // branch if so
	ora shflag
	sta shflag      // put shift bit in flag byte
	bpl ckut
spck2:
	sty sfdx        // save key number
ckut:	pla
ckit:	iny
	cpy #65
	bcs ckit1       // branch if finished
	dex
	bne scn30
	sec
	pla             // reload column info
	rol
	sta colm        // next column on keyboard
	bne scn20       // always branch
ckit1:	pla             // dump column output...all done
	jmp (keylog)    // evaluate shift functions
rekey:	ldy sfdx        // get key index
	lda (keytab),y   // get char code
	tax             // save the char
	cpy lstx        // same as prev char index?
	beq rpt10       // yes
	sty lstx
rpt10:  rts
scnout: rts
keylog: .word rekey
shflag: .byte 0
sfdx:   .byte 0
lstx:   .byte 0
mode1:  .fill 65, i
