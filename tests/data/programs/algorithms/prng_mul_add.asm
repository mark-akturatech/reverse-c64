// KB snippet random-numbers/16-bit-pseudo-random-generator-via-multiply-add, converted to
// KickAssembler (label colons, `asl` for `asl a`). Harness: the seed, `temp1` and a call.
.label temp1 = $fb
BasicUpstart2(start)
start:  jsr getrandom
        sta $0400
        rts
getrandom:

         lda random+1
         sta temp1
         lda random
         asl
         rol temp1
         asl
         rol temp1
         clc
         adc random
         pha
         lda temp1
         adc random+1
         sta random+1
         pla
         adc #$11
         sta random
         lda random+1
         adc #$36
         sta random+1

         rts
random: .word $1234
