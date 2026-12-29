// KB snippet sorting/sprite-order-sort-with-restart-index, as written (KickAssembler).
// Harness: the order list in zero page (the excerpt stores it with `STY sortorder,X`) set up, a call, then unrolled code that copies the sorted keys to the screen, not a sprite register (variant sort); the order list, keys and `MAXSPR`.
BasicUpstart2(start)
.label sortorder = $f0
.const MAXSPR = 8
start:  .for (var i = 0; i < 8; i++) {
            lda #i
            sta sortorder+i
        }
        jsr sortit
        .for (var i = 0; i < 8; i++) {
            ldy sortorder+i
            lda spry,y
            sta $0400+i
        }
        rts
sortit:
		ldx #$00
sortloop:  	ldy sortorder+1,x
	        lda spry,y
                ldy sortorder,x
                cmp spry,y
                bcs sortskip
                stx sortreload+1
sortswap:  	lda sortorder+1,x
                sta sortorder,x
                sty sortorder+1,x
                cpx #$00
                beq sortreload
                dex
                ldy sortorder+1,x
                lda spry,y
                ldy sortorder,x
                cmp spry,y
                bcc sortswap
sortreload:	ldx #$00
sortskip:  	inx
                cpx #MAXSPR-1
                bcc sortloop
        rts
spry:   .byte 90, 50, 200, 70, 120, 60, 180, 100
