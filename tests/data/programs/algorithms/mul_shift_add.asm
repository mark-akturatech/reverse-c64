// KB snippet maths/shift-and-add-8x8-to-16-bit-multiply, converted to KickAssembler (only the
// syntax changed: label colons, an `rts` after it). Harness: set the operands, call, keep A/Y.
.label num1 = $fb
.label num1Hi = $fc
.label num2 = $fd
BasicUpstart2(start)
start:  lda #$17
        sta num1
        lda #$0b
        sta num2
        jsr mult
        sta $0400
        sty $0401
        rts
mult:
 lda #$00
 tay
 sty num1Hi  // remove this line for 16*8=16bit multiply
 beq enterLoop

doAdd:
 clc
 adc num1
 tax

 tya
 adc num1Hi
 tay
 txa

loop:
 asl num1
 rol num1Hi
enterLoop:  // accumulating multiply entry point (enter with .A=lo, .Y=hi)
 lsr num2
 bcs doAdd
 bne loop
 rts
