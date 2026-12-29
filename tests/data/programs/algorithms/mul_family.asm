// Two copies of KB snippet maths/shift-and-add-8x8-to-16-bit-multiply on different cells
// (a shape family), converted to KickAssembler (label colons, an `rts` after each).
.label num1 = $fb
.label num1Hi = $fc
.label num2 = $fd
.label numB1 = $f7
.label numB1Hi = $f8
.label numB2 = $f9
BasicUpstart2(start)
start:  lda #$17
        sta num1
        sta numB1
        lda #$0b
        sta num2
        sta numB2
        jsr mult
        sta $0400
        sty $0401
        jsr multB
        sta $0402
        sty $0403
        rts
mult:
 lda #$00
 tay
 sty num1Hi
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
enterLoop:
 lsr num2
 bcs doAdd
 bne loop
 rts
multB:
 lda #$00
 tay
 sty numB1Hi
 beq enterLoopB
doAddB:
 clc
 adc numB1
 tax
 tya
 adc numB1Hi
 tay
 txa
loopB:
 asl numB1
 rol numB1Hi
enterLoopB:
 lsr numB2
 bcs doAddB
 bne loopB
 rts
