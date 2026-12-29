// KB snippet maths/8-bit-shift-and-subtract-division, converted to KickAssembler (lower case, `null_` for the label `null`,
// a KickAssembler keyword; label colons, an `rts` after it). Harness: X and Y, the call.
.label dividend = $fb
.label divisorhi = $fc
.label divisorlo = $fd
.label result = $fe
BasicUpstart2(start)
start:  ldx #$c8
        ldy #$07
        jsr div
        sta $0400
        rts
div: stx dividend   // store arguments
     sty divisorhi
     lda #$00       // divisor*128 is 16 bits large
     sta divisorlo
     sta result
     ldx #$08       // 8 bits for the result
loop: lsr divisorhi  // halve the divisor
     ror divisorlo
     sec
     lda dividend   // comparison
     sbc divisorlo
     tay
     lda #$00
     sbc divisorhi
     bcc null_
     sty dividend   // store newdividend
null_: rol result     // set bits in the result
     dex
     bne loop
     lda result
     rts
