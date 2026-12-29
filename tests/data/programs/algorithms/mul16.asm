// KB snippet 6502-instructions/16x16-to-32-bit-shift-and-add-multiply-2, converted to
// KickAssembler (label colons). Harness: the operands and the call.
.label temp0 = $f0
.label temp1 = $f1
.label temp2 = $f2
.label temp3 = $f3
.label temp4 = $f4
.label temp5 = $f5
.label temp6 = $f6
.label temp7 = $f7
BasicUpstart2(start)
start:  lda #$34
        sta temp0
        lda #$12
        sta temp1
        lda #$78
        sta temp2
        lda #$06
        sta temp3
        jsr mult16
        rts
mult16:
lda #0				// product
sta temp4
lda #0
sta temp5
lda #$00
sta temp6 		        // clear upper bits of product
sta temp7
ldx #$10 			// set binary count to 16
shift_r:
lsr temp1 			// divide multiplier by 2
ror temp0
bcc rotate_r
lda temp6 			// get upper half of product and add multiplicand
clc
adc temp2
sta temp6
lda temp7
adc temp3
rotate_r:
ror 				// rotate partial product
sta temp7
ror temp6
ror temp5
ror temp4
dex
bne shift_r
rts
