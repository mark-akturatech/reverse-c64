// Near miss: KB snippet random-numbers/16-bit-galois-lfsr-random-generator with only the
// cells of its exclusive-or stores changed: the shifted seed is `seed`, the stores go to
// `other`. The algorithm shape (operands masked) is the snippet's; the data flow is not an LFSR.
.const magic = $002d
BasicUpstart2(start)
start:  jsr rand
        jsr rand
        lda other
        sta $0400
        rts
rand:
 lda seed
 beq lowZero

 asl seed
 lda seed+1
 rol
 bcc noEor

doEor:
  eor #>magic
  sta other+1
  lda other
  eor #<magic
  sta other
  rts

lowZero:
 lda seed+1
 beq doEor

 asl
 beq noEor
 bcs doEor

noEor:
 sta other+1
 rts
seed:   .word $1234
other:  .word $5678
