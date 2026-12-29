// KB snippet 1541-internals/block-checksum-by-eor, converted to KickAssembler (label colons).
// Harness: the buffer pointer and a call.
.label BUFPNT = $fb
BasicUpstart2(start)
start:  lda #<buffer
        sta BUFPNT
        lda #>buffer
        sta BUFPNT+1
        jsr CHKBLK
        sta $0400
        rts
CHKBLK:	lda #0          // GET EOR CHECKSUM
	tay
//
CHKB10:	eor (BUFPNT),y
	iny
	bne CHKB10
//
	rts             // RETURN CHECKSUM IN .A
.align $100
buffer: .fill 256, i ^ $5a
