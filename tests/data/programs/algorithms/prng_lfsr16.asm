// KB snippet random-numbers/16-bit-galois-lfsr-random-generator, converted to KickAssembler
// (label colons). Harness: `magic` (a full-period constant), the seed, two calls.
.const magic = $002d
BasicUpstart2(start)
start:  jsr rand
        jsr rand
        lda seed
        sta $0400
        rts
rand:
 lda seed
 beq lowZero // $0000 and $8000 are special values to test for

 // Do a normal shift
 asl seed
 lda seed+1
 rol
 bcc noEor

doEor:
  // high byte is in .A
  eor #>magic
  sta seed+1
  lda seed
  eor #<magic
  sta seed
  rts

lowZero:
 lda seed+1
 beq doEor // High byte is also zero, so apply the EOR

 // wasn't zero, check for $8000
 asl
 beq noEor // if $00 is left after the shift, then it was $80
 bcs doEor // else, do the EOR based on the carry bit as usual

noEor:
 sta seed+1
 rts
seed:   .word $1234
