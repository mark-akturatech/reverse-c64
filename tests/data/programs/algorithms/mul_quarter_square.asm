// KB snippet optimisation/signed-8x8-multiply-with-a-table-of-quarter-squares, converted to
// KickAssembler (lower case, label colons). Harness: the call, `NEG` (the snippet's other
// routine, not shown) as an `rts`, and the tables it reads.
.label XTMP = $fb
.label RL = $fc
BasicUpstart2(start)
start:  ldx #$05
        ldy #$07
        jsr MUL
        stx $0400
        sty $0401
        rts
NEG:    rts
MUL:     stx XTMP     // storing X for later use
         tya
         eor XTMP     // getting the sign of the final product
         bmi NEG      // take another routine if the final product will be negative
         lda ABS,x    // this is the (a+b) part
         clc
         adc ABS,y
         sta XTMP
         lda ABS,x    // (abs(a)-abs(b))
         sec
         sbc ABS,y
         tay
         ldx ABS,y   // ((a-b)/2)^2 will be always positive
         ldy XTMP
         lda SQRL,y  // ((a+b)/2)^2
         sec
         sbc SQRL,x  // -((a-b)/2)^2
         sta RL
         lda SQRH,y
         sbc SQRH,x
         tay
         ldx RL
         rts
.align $100
ABS:    .fill 256, i < 128 ? i : 256 - i
SQRL:   .fill 256, <((i * i) / 4)
SQRH:   .fill 256, >((i * i) / 4)
