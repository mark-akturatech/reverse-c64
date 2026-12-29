// KB snippet maths/convert-a-to-decimal-digits-by-repeated-subtraction (both routines),
// converted to KickAssembler (routine labels; `!:`/`!-` for the anonymous labels). Harness:
// a value in A, a call to each.
BasicUpstart2(start)
start:  lda #$c5
        jsr todec3
        sty $0400
        stx $0401
        sta $0402
        lda #$2a
        jsr todec2
        stx $0403
        sta $0404
        rts
todec3:
  ldy #$2f
  ldx #$3a
  sec
!:iny
  sbc #100
  bcs !-
!:dex
  adc #10
  bmi !-
  adc #$2f
  rts
todec2:
  ldx #$3a
  sec
  sbc #$64
!:dex
  adc #$0a
  bmi !-
  adc #$2f
  rts
